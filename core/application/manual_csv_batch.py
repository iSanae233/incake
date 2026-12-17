"""Bind manual template facts to a single locked ledger and explicit user decisions."""
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json

from core import accounts_registry
from core.entry_records import content_of
from core.account_declarations import list_accounts
from core.application import manual_double
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month, month_last_day
from core.domain import statement_accounts
from core.domain.manual_block import META_ID
from core.journal.core.data import Transaction
from core.ledger_months import impacted_closed


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _conflict():
    raise CorrectionError('文件、账户、用途或账本已改变，请重新预览。', 'preview_token', 'batch_stale', 409)


def _accounts(root, month, queries):
    correction_month(month)
    if month == '9999-12':
        raise CorrectionError('请选择有效月份。', 'month')
    declared = statement_accounts.declarations(list_accounts(root))
    active = manual_double.account_options(root, month_last_day(month), policy_files=queries.report_files.policy_files)
    result = {}
    for row in accounts_registry.ensure(root, write=False):
        product = 'credit_card' if row['type'] == 'credit' else 'deposit'
        balances = statement_accounts.currency_options(row, declared, product)
        balances = {unit: account for unit,account in balances.items()
                    if active.get(account,{}).get('role') == 'funding' and unit in active[account]['currencies']}
        if balances:
            result[row['id']] = (dict(account_id=row['id'], name=row['name'], product=product,
                                      currencies=sorted(balances)), balances)
    return result


def options(root, month, queries):
    return [row for row, _ in _accounts(root,month,queries).values()]


def _decisions(values, lines):
    if not isinstance(values,list) or len(values)>len(lines):
        raise CorrectionError("请逐行核对用途。", "decisions")
    result = {}
    for value in values:
        if (not isinstance(value,dict) or set(value)-{'row','kind','category','to_account'}
                or type(value.get('row')) is not int or value['row'] not in lines or value['row'] in result
                or not all(isinstance(v,str) for k,v in value.items() if k!='row')):
            raise CorrectionError("请核对行号和用途。", "decisions")
        required = {'row', 'kind'}
        if value.get('kind') != 'skip':
            required.add('to_account' if value.get('kind') == 'transfer' else 'category')
        if set(value) != required:
            raise CorrectionError('请逐行确认用途或明确跳过。', 'decisions', row=value['row'])
        result[value['row']]=value
    return result


def _choices(roles, source, unit, positive, card):
    choices=[]
    if source in roles and roles[source]['role']=='funding' and unit in roles[source]['currencies']:
        kinds = [('refund','expense')] if positive else [('expense','expense')]
        if positive and not card:
            kinds.insert(0,('income','income'))
        for kind, role in [*kinds,('transfer','funding')]:
            permitted = {k: v for k,v in roles.items()
                         if v['role']==role and k!=source and unit in v['currencies']}
            labels = Counter(v['name'] for v in permitted.values())
            targets=[dict(value=k,label=v['name'] if labels[v['name']] == 1 else f"{v['name']} {k}")
                     for k,v in permitted.items()]
            if targets:
                choices.append(dict(kind=kind, options=targets))
    return [*choices, dict(kind='skip', options=[])]


def _entry(item, choice, account, currency, options):
    kind=choice.get('kind')
    if kind=='skip':
        return None
    target=choice.get('to_account' if kind=='transfer' else 'category')
    if not any(c['kind']==kind and any(o['value']==target for o in c['options']) for c in options):
        raise CorrectionError("请重新选择有效的用途和对方账户。", 'decisions', row=item['row'])
    delta=Decimal(item['account_delta'])
    debit,credit=(account,target) if delta>0 else (target,account)
    return dict(kind='double_entry',date=item['booking_date'],currency=currency,amount=format(abs(delta),'f'),
                debit=dict(account=debit),credit=dict(account=credit),note=item['description'])


def _existing(root, queries, month, account, unit, omit):
    movements=[]
    journal=[]
    for txn in queries.load(root).entries:
        if not isinstance(txn,Transaction) or (txn.meta or {}).get(META_ID) in omit:
            continue
        journal.append([(txn.meta or {}).get(META_ID),content_of(txn)])
        if txn.date.isoformat()[:7]!=month:
            continue
        for post in txn.postings:
            if post.account==account and post.units and post.units.currency==unit:
                movements.append((txn.date.isoformat(),str(post.units.number),txn.narration,
                                  sorted(p.account for p in txn.postings)))
    return movements, _hash(journal)


def _line(item):
    return dict(row=item['row'],date=item['booking_date'],description=item['description'],
                amount=item['account_delta'])


def _signature(line):
    return line['date'], Decimal(line['amount']), line['description']


def _compare(rows, prior):
    """Only show evidence. No previous identity or classification is copied."""
    # A local line number may identify a row within its own file only. First
    # reserve exact matches; a weaker comparison cannot consume the same row.
    remaining = list(range(len(rows)))
    unclaimed = list(range(len(prior)))
    for row in rows:
        row.update(comparison='new', candidates=[])
    keys = [_signature(row) for row in rows]
    old = [_signature(line) for line in prior]
    for threshold, kind in ((3,'same'),(2,'changed')):
        edges = {i: [j for j in unclaimed if sum(a == b for a,b in zip(keys[i],old[j])) >= threshold]
                 for i in remaining}
        owners = Counter(j for matches in edges.values() for j in matches)
        for i, matches in edges.items():
            if matches:
                unique = len(matches) == 1 and owners[matches[0]] == 1
                rows[i].update(duplicate=True, comparison=kind if unique else 'ambiguous',
                               candidates=[prior[j] for j in matches])
        remaining = [i for i in remaining if not edges[i]]
        unclaimed = [j for j in unclaimed if j not in owners]
    return [prior[j] for j in unclaimed]


def _history(bindings,root,storage,scope,requested,record):
    previous=[]
    for batch in storage.previous(scope):
        if not batch['complete']:
            # A final acknowledgement may have been lost. A partly written
            # predecessor cannot safely be replaced with a revised file.
            saved,_ = _receipt(bindings,root,batch['batch_id'],batch,storage)
            if len(saved) != len(batch['operations']):
                raise CorrectionError('另有部分保存的批次，请先重新选择原文件并核实。',code='batch_partial',status=409)
        previous.append(batch)
    previous.sort(key=lambda b: (b['created_at'],b['batch_id']),reverse=True)
    options=[dict(batch_id=b['batch_id'],created_at=b['created_at'],count=len(b['lines'])) for b in previous]
    if record:
        requested=record.get('compare_batch_id')
    elif requested is None and len(previous)==1:
        requested=previous[0]['batch_id']
    source=next((b for b in previous if b['batch_id']==requested),None)
    if requested and not source:
        _conflict()
    return options, source


def _receipt(bindings, root, batch, record, storage):
    if record['mode']=='correction':
        cid = record.get('correction_id') or storage.find_draft(batch)
        if not cid:
            return {},None
        draft=bindings.draft_load(root,cid)
        if draft.get('_create_key')!=batch or draft.get('state')=='cancelled':
            _conflict()
        return {},draft['id']
    ids={}
    for op in record['operations']:
        try:
            found=bindings.create_entry(root,dict(receipt_only=True,idempotency_key=op['operation_id'],entry=op['entry']))
        except CorrectionError as exc:
            if exc.code!='entry_receipt_missing':
                raise
            continue
        ids[op['operation_id']]=found['id']
    if record.get('complete') and list(ids.values())!=record['entry_ids']:
        _conflict()
    return ids,None


def _current_attempt(root, bindings, store, key, token):
    """A cancelled, never-published draft consumes its token, not the CSV forever."""
    while True:
        storage = store(root, key)
        record = storage.read()
        if not record or record['mode'] != 'correction':
            return key, storage, record
        cid = record.get('correction_id') or storage.find_draft(key)
        if not cid:
            return key, storage, record
        draft = bindings.draft_load(root, cid)
        if draft.get('_create_key') != key:
            _conflict()
        if draft.get('state') != 'cancelled':
            return key, storage, record
        if token == record['preview_token'] or (draft.get('_execution') or {}).get('committed'):
            _conflict()
        # Keep the original receipt. Include the verified cancelled generation
        # in both the new preview proof and the next draft's idempotency key.
        key = _hash([key, 'cancelled', cid])


def process(root, bindings, adapter, store, data, form, values, *, confirm):
    queries=bindings.queries
    month, product, account_id, currency=(form.get(k) for k in ('month','product','account_id','currency'))
    selected=_accounts(root,month,queries).get(account_id)
    if not selected or selected[0]['product']!=product or currency not in selected[1]:
        raise CorrectionError('请选择当前账本的有效账户和币种。','account_id')
    account=selected[1][currency]
    try:
        facts=adapter.parse(data,currency=currency,product=product)
    except adapter.Invalid as exc:
        if exc.code == 'service_unavailable':
            raise CorrectionError('受限解析服务不可用，请检查应用安装。', 'file', exc.code, status=503) from None
        raise CorrectionError('请核对模板表头、日期、摘要和金额。','file',exc.code,row=exc.row) from None
    items=facts['transactions']
    if not 1<=len(items)<=100:
        raise CorrectionError('请每批补记 1 至 100 行。','file','batch_size')
    if any(item['booking_date'][:7]!=month for item in items):
        raise CorrectionError('文件包含其他月份，请按记账月拆分后再补记。','month','mixed_month')
    decisions=_decisions(values,{item['row'] for item in items})
    scope=[queries.scopes.root_key(root),month,product,account_id,account,currency]
    key=_hash([*scope,sha256(data).hexdigest()])
    token=form.get('preview_token')
    key,storage,record=_current_attempt(root,bindings,store,key,token)
    reason=form.get('reason','').strip()
    if len(reason) > 2000:
        raise CorrectionError('更正原因应在 2000 字以内。', 'reason')
    lookup=form.get('receipt_only')=='true'
    result=dict(rows=[],entry_ids=[],preview_token=None,batch_id=key,affected_months=[],
                previous_batches=[],compare_batch_id=None,missing=[])
    receipts={}
    if confirm and (not token or (not lookup and form.get('confirmed')!='true')):
        raise CorrectionError('请确认本批内容。','confirmed')
    if record:
        if record.get('batch_id')!=key:
            _conflict()
        if confirm and (record['preview_token']!=token or record['decisions']!=values or record['reason']!=reason):
            _conflict()
        receipts,cid=_receipt(bindings,root,key,record,storage)
        if cid or len(receipts)==len(record['operations']):
            return dict(result, mode='draft' if cid else 'posted', entry_ids=list(receipts.values()),correction_id=cid,
                        affected_months=record['affected_months'])
        if not confirm:
            if values and record['decisions'] != values:
                _conflict()
            values=record['decisions']
            reason=record['reason']
            decisions=_decisions(values,{item['row'] for item in items})
    if lookup:
        raise CorrectionError('未查到完整批次回执，请用原确认内容重试。',code='batch_receipt_missing',status=409,
                              entry_ids=list(receipts.values()))
    previous,compared=_history(bindings,root,storage,_hash(scope),form.get('compare_batch_id'),record)
    result.update(previous_batches=previous,compare_batch_id=compared['batch_id'] if compared else None)
    affected=impacted_closed(root,[month],has_issued=queries.month_reads.has_issued,
                             list_months=queries.month_reads.known_months)
    existing,journal=_existing(root,queries,month,account,currency,set(receipts.values()))
    counts=Counter((i['booking_date'],Decimal(i['account_delta'])) for i in items)
    roles_by_date={}
    operations=[]
    for i in items:
        day,amount,index=i['booking_date'],i['account_delta'],i['row']
        if day not in roles_by_date:
            roles_by_date[day]=manual_double.account_options(root,date.fromisoformat(day),
                                                             policy_files=queries.report_files.policy_files)
        choices=_choices(roles_by_date[day],account,currency,Decimal(amount)>0,product=='credit_card')
        matches=[m for m in existing if m[0]==day and Decimal(m[1])==Decimal(amount)]
        row=dict(_line(i),
                 duplicate=bool(matches or counts[day,Decimal(amount)]>1),choices=choices)
        result['rows'].append(row)
        if index not in decisions:
            continue
        decision=decisions[index]
        entry=_entry(i,decision,account,currency,choices)
        if entry is None:
            continue
        if decision['kind']=='transfer' and any(decision['to_account'] in m[3] for m in matches):
            raise CorrectionError('账本已有可能相同的转账，请核对后跳过此行。','decisions','transfer_duplicate',row=index)
        manual_double.prepare(root,entry,queries=queries,preview=True)
        operations.append(dict(type='manual_create',entry=entry,operation_id='op-'+_hash([key,index])[:32]))
    mode='correction' if affected else 'post'
    result.update(mode='review',affected_months=affected)
    basis=[key,values,existing,affected,operations,list(map(dict,result['rows']))]
    result['missing']=_compare(result['rows'],compared['lines'] if compared else [])
    if not record or record.get('version') == 2:
        basis.extend([journal,selected,previous,result['compare_batch_id'],result['missing'],result['rows']])
    if len(decisions)==len(items) and operations:
        result.update(mode=mode,preview_token=_hash(basis))
        if record and (record['preview_token'] != result['preview_token'] or record['mode'] != mode):
            _conflict()
        if record:
            completed,remaining=[],[]
            for item in items:
                index=item['row']
                if decisions[index]['kind']!='skip':
                    op_id='op-'+_hash([key,index])[:32]
                    (completed if op_id in receipts else remaining).append(index)
            result.update(entry_ids=list(receipts.values()),
                          recovery=dict(decisions=values,reason=reason,completed_rows=completed,
                                        remaining_rows=remaining))
    if not confirm:
        return result
    if not result['preview_token'] or token!=result['preview_token']:
        _conflict()
    if record is None:
        record=dict(version=2,batch_id=key,scope=_hash(scope),mode=mode,operations=operations,decisions=values,
                    created_at=datetime.now(timezone.utc).isoformat(),compare_batch_id=result['compare_batch_id'],
                    preview_token=token,reason=reason,affected_months=affected,
                    lines=[_line(i) for i in items],complete=False)
        storage.save(record)
    ids=[]
    if mode=='correction':
        body=dict(idempotency_key=key,operations=operations,reason={'code':'other','text':reason,
                                                                 'confirmed':True} if reason else None)
        value,_=bindings.draft_create(root,body)
        record['correction_id']=value['correction']['id']
    else:
        ids=[bindings.create_entry(root,dict(op['entry'],idempotency_key=op['operation_id']))['id']
             for op in operations]
    record.update(complete=True,entry_ids=ids)
    storage.save(record)
    return dict(result, mode='draft' if mode=='correction' else 'posted',entry_ids=ids,
                correction_id=record.get('correction_id'),preview_token=None)
