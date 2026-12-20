"""Period ledger movements, logical tree, and explicit FX bridges.

All sums are Decimal before rendering. A physical account is represented once;
per-item fixed assets use uniquely tied original postings, never copied totals.
"""
from collections import defaultdict, Counter
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib

from core.journal.core.data import Transaction, Open, Close
from core.report_language import bilingual, group_title
from core.domain import policy_rules as policy
from core.domain import accounting_policy
from core import hierarchy, accounts_registry
from core import report_model as rm
from core.domain.market_prices import exchange_rates, month_end_rates


ZERO=Decimal(0)
FIELDS=('opening','debit','credit','closing','bridge')


def empty():return dict.fromkeys(FIELDS,ZERO)


def debit_credit(movement):
    """Presentation columns from the same Decimal movement, including unknowns."""
    out={k:movement[k] for k in ('debit','credit','bridge')}
    for key in ('opening','closing'):
        value=movement[key]
        out[key+'_debit']=None if value is None else max(value,ZERO)
        out[key+'_credit']=None if value is None else max(-value,ZERO)
    return out


def movements(postings,start,end,ccys,entries,version,account, *, unconverted=None):
    """One monetary account (or a proved subset), in native and reporting CNY."""
    rs,re=exchange_rates(entries,start,ccys),exchange_rates(entries,end,ccys)
    monthly=month_end_rates(entries,ccys,end)
    out={};cny=empty()
    fixed=account.startswith('Equity:') or (version>=2 and account.startswith(('Income:','Expenses:')))
    for txn,p in postings:
        if txn.date>=end:continue
        c,v=rm.cost_ccy_num(p)
        if c not in ccys and unconverted is None:
            continue
        native=out.setdefault(c,empty())
        if txn.date<start:
            native['opening']+=v
        else:
            key='debit' if v>=0 else 'credit'
            native[key]+=abs(v)
        native['closing']+=v
        if c not in ccys:
            if v:
                unconverted.add(c)
            continue
        rate=monthly(txn.date.strftime('%Y-%m'))[c]
        opening_rate = rate if fixed else rs[c]
        closing_rate = rate if fixed else re[c]
        movement_rate = opening_rate if txn.date < start else rate
        if unconverted is not None and v and any(not r.is_finite() or r <= 0
                                                 for r in (movement_rate, closing_rate)):
            unconverted.add(c)
            continue
        if txn.date < start:
            cny['opening'] += v * opening_rate
        else:
            cny[key] += abs(v) * rate
        cny['closing'] += v * closing_rate
    for v in out.values():
        assert v['opening']+v['debit']-v['credit']==v['closing']
    cny['bridge']=cny['closing']-cny['opening']-cny['debit']+cny['credit']
    return out,cny


def _id(parts):return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:20]


def _durable_ref(txn, posting):
    for meta in (posting.meta or {}, txn.meta or {}):
        if meta.get('durable_id') or meta.get('fa_id'):
            return meta.get('durable_id') or meta['fa_id']
    return None


def _allocation(root,entries,accounts,items,*,schedule_for,base):
    """Unique cost/date/amount or explicit id, and generated depreciation facts."""
    allocations=defaultdict(lambda:defaultdict(list));used=set()
    item_keys=defaultdict(list);cost_keys=defaultdict(list)
    for item in items:
        item_keys[(str(item['date']),str(item.get('currency',item.get('ccy',base))),Decimal(str(item['cost'])))].append(item)
    id_counts = Counter(item['id'] for item in items)
    by_id = {item['id']: item for item in items if id_counts[item['id']] == 1}
    rows=[]
    for ti,e in enumerate(entries):
        if not isinstance(e,Transaction):continue
        for pi,p in enumerate(e.postings):
            if not p.units or p.account not in accounts:continue
            c,v=rm.cost_ccy_num(p);rows.append((ti,pi,e,p,c,v))
            if accounts[p.account]=='固定资产':cost_keys[(str(e.date),c,v)].append((ti,pi,e,p))
    for key,candidates in cost_keys.items():
        matches=item_keys.get(key,[])
        if len(candidates)==len(matches)==1:
            ti,pi,e,p=candidates[0];it=matches[0]
            explicit = _durable_ref(e, p)
            if not explicit and it['id'] in by_id:
                allocations[it['id']][p.account].append((e,p));used.add((ti,pi))
    names=Counter(it.get('name') for it in items)
    for ti,pi,e,p,c,v in rows:
        if (ti,pi) in used:continue
        explicit = _durable_ref(e, p)
        target = by_id.get(explicit)
        if not explicit and 'dep-auto' in (e.tags or ()) and accounts[p.account]=='累计折旧':
            for it in items:
                if names[it.get('name')]!=1 or it['id'] not in by_id:continue
                sched=schedule_for(root,it)
                periods={d:amt for _,d,amt in sched['periods']}
                if (e.narration or '').startswith(it['name']+' 第') and periods.get(e.date)==-v:
                    target=it;break
        if target is not None:
            allocations[target['id']][p.account].append((e,p));used.add((ti,pi))
    remaining=defaultdict(list)
    for ti,pi,e,p,_,_ in rows:
        if (ti,pi) not in used:remaining[p.account].append((e,p))
    return allocations,remaining


def build(root,entries,start,end,ccys,*,version,files,currency=None,q='',locale="zh-CN"):
    cn=rm.cn_map(entries);pol=files.policy_files.projection(root)
    accounts={};closed=set();postings=defaultdict(list)
    for e in entries:
        if isinstance(e,Open) and e.date<end:
            accounts[e.account]=dict(account=e.account,cn_l1=cn.get(e.account,('',''))[0],
                cn_l2=cn.get(e.account,('',''))[1],closed=False,currencies=list(e.currencies or ()))
        elif isinstance(e,Close) and e.date<end:closed.add(e.account)
        elif isinstance(e,Transaction) and e.date<end:
            for p in e.postings:
                if p.units:postings[p.account].append((e,p))
    for acc in postings:
        accounts.setdefault(acc,dict(account=acc,cn_l1=cn.get(acc,('',''))[0],cn_l2=cn.get(acc,('',''))[1]))
    for acc,row in accounts.items():row['closed']=acc in closed
    rows=list(accounts.values());levels=hierarchy.derive(rows,unit_cost=accounting_policy.unit_cost(pol))
    registry=accounts_registry.index_by_account(accounts_registry.load(root))
    logical=hierarchy.tree(rows,unit_cost=accounting_policy.unit_cost(pol),levels=levels,registry_index=registry,durables=[])
    fixed={a:r['cn_l1'] for a,r in accounts.items() if r['cn_l1'] in ('固定资产','累计折旧')}
    items=[it for it in files.ledger_assets(root) if str(it['date'])<end.isoformat()]
    allocation,leftovers=_allocation(root,[e for e in entries if e.date<end],fixed,items,schedule_for=files.asset_schedule,base=accounting_policy.base_of(ccys))
    issues=[];result=[]
    def warning(code,message,accs):return dict(code=code,message=message,accounts=sorted(accs),severity='warning')

    def require_conversion(node, currencies, account):
        if not currencies:
            return
        node["_currency_unknown"] = True
        node["complete"] = False
        for affected, code, message in (
            (currencies - set(ccys), "unconfigured_currency", "原币余额已列出，币种须纳入列报范围后才能折算"),
            (currencies & set(ccys), "missing_exchange_rate", "原币余额已列出，折算缺少有效汇率"),
        ):
            if affected:
                node["issues"].append(dict(code=code, message=message, severity="error",
                                           currencies=sorted(affected), accounts=[account]))

    def leaf_account(acc,parts,parent,depth,subset=None,kind='attr',label=None):
        source = postings[acc] if subset is None else subset
        unconverted = set()
        money,cny=movements(source,start,end,ccys,entries,version,acc,unconverted=unconverted)
        if not money and subset is None:
            money={c:empty() for c in accounts.get(acc,{}).get('currencies',[]) if c in ccys}
        root_name=acc.split(':')[0]
        display = label or cn.get(acc,('',''))[1] or acc
        if locale == "en" and subset is not None:
            display = group_title(display)
        node=make(kind,display,root_name,parts,parent,depth,account=acc,closed=acc in closed)
        require_conversion(node, unconverted, acc)
        children=[]
        for c,m in sorted(money.items()):
            child=make('currency',c,root_name,parts+[c],node['id'],depth+1,account=acc,currency=c,closed=acc in closed)
            child['_by']={c:m}
            child['_cny']=movements([(t,p) for t,p in source if rm.cost_ccy_num(p)[0]==c],
                                    start,end,ccys,entries,version,acc,unconverted=set())[1]
            if c in unconverted:
                child["_currency_unknown"] = True
                child["complete"] = False
            children.append(child)
        node['_cny']=cny;node['_by']=money;node['_children']=children
        if acc==policy.get('fx.technical_equity','Equity:FXTranslation',pol):
            node['label']+=bilingual(locale, '（技术对冲，不是报表权益或OCI）',
                                     ' (technical offset; excluded from equity and OCI)')
        return node

    def make(kind,label,root_name,parts,parent,depth,**extra):
        node=dict(id=_id(parts),parent_id=parent,depth=depth,label=label,kind=kind,root=root_name,
            account=None,currency=None,closed=False,issues=[],complete=True,_parts=parts,_children=[],_by={},_cny=empty())
        node.update(extra)
        return node

    def roll(node):
        if node['_children']:
            node['_by']={};node['_cny']=empty()
            for child in node['_children']:
                roll(child)
                if child.get("_currency_unknown"):
                    node["_currency_unknown"] = True
                    node["complete"] = False
                for c,m in child['_by'].items():
                    target=node['_by'].setdefault(c,empty())
                    for f in FIELDS:target[f]+=m[f]
                for f in FIELDS:node['_cny'][f]+=child['_cny'][f]
            keys=tuple(debit_credit(empty()))
            node['_display_cny']={k:sum((child['_display_cny'][k] for child in node['_children']),ZERO) for k in keys}
            node['_display_by']={}
            for child in node['_children']:
                for c,shown in child['_display_by'].items():
                    target=node['_display_by'].setdefault(c,dict.fromkeys(keys,ZERO))
                    for k in keys:target[k]+=shown[k]
        else:
            node['_display_cny']=debit_credit(node['_cny'])
            node['_display_by']={c:debit_credit(m) for c,m in node['_by'].items()}
        node['accounts']=sorted(set(([node['account']] if node['account'] else [])+[a for child in node['_children'] for a in child['accounts']]))

    def convert(src,parts,parent,depth):
        parts=parts+[src.get('account') or src['kind']+':'+src['label']]
        acc=src.get('account')
        if acc and not src.get('structural'):
            return leaf_account(acc,parts,parent,depth,kind=src['kind'],label=src['label'])
        display = group_title(src["label"]) if locale == "en" and src["kind"] == "l1" else src["label"]
        node=make(src['kind'],display,src['root'],parts,parent,depth,closed=bool(src.get('closed')))
        if src['kind']=='l1' and src['label']=='固定资产':
            for it in items:
                ip=parts+[it['id']];item=make('l2',it['name'],src['root'],ip,node['id'],depth+1)
                if allocation[it['id']]:
                    for acc in fixed:
                        subset=allocation[it['id']].get(acc,[])
                        attr='原值' if fixed[acc]=='固定资产' else '减：累计折旧'
                        item['_children'].append(leaf_account(acc,ip+[acc],item['id'],depth+2,subset,'attr',attr))
                else:
                    item['complete']=False
                    item['_unknown']=True
                    item['issues'].append(warning('item_not_allocated','台账件未找到唯一的总账依据；金额保留在未分配行',list(fixed)))
                node['_children'].append(item)
            if any(leftovers.values()):
                up=parts+['unallocated'];un=make('unallocated',bilingual(locale,'未分配固定资产明细（总账保留一次）','Unallocated fixed assets (included once)'),src['root'],up,node['id'],depth+1)
                un['complete']=False;un['issues']=[warning('fixed_asset_unallocated','没有可靠逐件依据的总账金额未猜测分配',list(leftovers))]
                for acc,subset in leftovers.items():
                    un['_children'].append(leaf_account(acc,up+[acc],un['id'],depth+2,subset,'attr','原值' if fixed[acc]=='固定资产' else '减：累计折旧'))
                node['_children'].append(un)
            return node
        # Mixed commodities share the same real monetary account/adjustment.
        symbols={p.units.currency for a in [s.get('account') for s in src.get('children',[])] if a
                 for _,p in postings[a] if p.cost and p.units.currency not in ccys}
        if src['kind']=='l2' and symbols and any(s['kind']=='attr' for s in src['children']):
            for symbol in sorted(symbols):
                sp=parts+['symbol:'+symbol];instrument=make('l3',symbol,src['root'],sp,node['id'],depth+1)
                for child in src['children']:
                    account=child.get('account')
                    if not account:continue
                    subset=[(t,p) for t,p in postings[account] if p.cost and p.units.currency==symbol]
                    if subset:instrument['_children'].append(leaf_account(account,sp+[account],instrument['id'],depth+2,subset,'attr','成本'))
                node['_children'].append(instrument)
            up=parts+['unallocated'];un=make('unallocated',bilingual(locale,'法币余额与共享计量调整（未分摊）','Fiat balances and shared adjustments (unallocated)'),src['root'],up,node['id'],depth+1)
            remaining=[]
            for child in src['children']:
                account=child.get('account')
                if not account:continue
                subset=[(t,p) for t,p in postings[account] if not (p.cost and p.units.currency in symbols)]
                if subset:remaining.append(leaf_account(account,up+[account],un['id'],depth+2,subset,'attr','法币余额（按账面成本币）' if child['label']=='成本' else child['label']))
            un['issues']=[warning('mixed_instruments_unallocated','标的成本依原账逐项列示；法币余额及共享计量调整未猜测分摊',[s['account'] for s in src['children'] if s.get('account')])]
            un['_children']=remaining
            if remaining:node['_children'].append(un)
        else:node['_children']=[convert(s,parts,node['id'],depth+1) for s in src.get('children',[])]
        return node

    roots=[]
    for root_name,label in rm.ROOT_CN.items():
        parent=make('category',group_title(label) if locale == "en" else label,root_name,[root_name],None,0)
        parent['_children']=[convert(n,[root_name],parent['id'],1) for n in logical if n['root']==root_name]
        if parent['_children']:roll(parent);roots.append(parent)
    def emit(node):
        by=node['_by'];native=next(iter(by.values())) if len(by)==1 else None
        result.append({k:v for k,v in node.items() if not k.startswith('_')})
        # Keep 'currency' exclusive to filterable leaves. Subtotals use the
        # sole proved unit of their native values, never the reporting base.
        result[-1]['native_currency']=next(iter(by)) if native is not None else None
        result[-1]['native']={f:float(v) for f,v in native.items()} if native is not None else None
        unknown = node.get('_unknown') or node.get('_currency_unknown')
        cny={f:(None if unknown else v.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)) for f,v in node['_cny'].items()}
        result[-1]['cny']={f:float(v) if v is not None else None for f,v in cny.items()}
        shown_native=next(iter(node['_display_by'].values())) if len(by)==1 else None
        result[-1]['display']={
            'cny':{f:(None if unknown else float(v.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))) for f,v in node['_display_cny'].items()},
            'native':{f:float(v) for f,v in shown_native.items()} if shown_native is not None else None}
        issues.extend(node['issues'])
        for child in node['_children']:emit(child)
    for node in roots:emit(node)
    if currency or q:
        by_id={n['id']:n for n in result};keep=set();needle=q.strip().casefold()
        for n in result:
            if currency and n['currency'] != currency:
                continue
            labels = [n['label'], n['account'] or '']
            if currency and needle:
                parent = by_id.get(n['parent_id'])
                while parent is not None:
                    labels.append(parent['label'])
                    parent = by_id.get(parent['parent_id'])
            if needle in ' '.join(labels).casefold():
                keep.add(n['id'])
                # Keep descendants when a matching account/label is selected.
                if not currency:
                    prefix=n['id'];todo=[prefix]
                    while todo:
                        parent=todo.pop()
                        children=[c['id'] for c in result if c['parent_id']==parent]
                        keep.update(children);todo+=children
        for ident in list(keep):
            parent=by_id[ident]['parent_id']
            while parent:keep.add(parent);parent=by_id[parent]['parent_id']
        result=[n for n in result if n['id'] in keep]
    return result,issues
