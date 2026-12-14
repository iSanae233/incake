"""Read-only, source-bound report components. Never a client-supplied account filter."""
from core.domain.accounting_policy import base_of
from core.number_codec import num
from collections import defaultdict
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path
import hashlib
import json

from core.journal.core.data import Transaction
from core import entry_records as entries, hierarchy,period_balances,reporting_facts
from core.contracts.storage_values import ReadChangedError
from core.contracts.errors import ViewError
from core import report_model as rm
from core import statement_payloads as rj
ZERO=Decimal(0)
CENT=Decimal('.01')
SCOPE_VERSION=2
FROZEN_SCOPE_PREFIX = "v3:"
LIVE_SCOPE_PREFIX = "live-v3:"


def money(value):
    return Decimal(str(num(value)))


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode('utf-8')).hexdigest()


class Model:
    """One Source's members, collected where its existing rows are classified."""
    def __init__(self,selected,cn,facts,components,unit_cost):
        self.selected,self.cn,self.facts,self.components=selected,cn,facts,components
        self.signature = None
        self.view_proof = None
        self.start=date.fromisoformat(selected.month+'-01')
        self.version=selected.version
        bases=defaultdict(list)
        for base,(_,adjustment) in unit_cost.items():bases[adjustment].append(base)
        self.adjustments={adjustment:owners[0] for adjustment,owners in bases.items() if len(owners)==1}
        self.postings=defaultdict(list)
        for txn in selected.entries:
            if isinstance(txn,Transaction) and txn.date<selected.cutoff:
                for index,p in enumerate(txn.postings):
                    if p.units:self.postings[p.account].append((txn,index,p))
        self.members=defaultdict(list)
        self.invalid={}
        self.presentation={}

    def _member(self,account,value,refs,*,kind=None,symbol=None,currency=None,amount=None):
        return dict(account=account,value=value,raw_value=value,refs=refs,kind=kind,symbol=symbol,
                    currency=currency,amount=amount,l1=self.cn.get(account,('',''))[0],
                    owner=self.adjustments.get(account,account))

    def whole(self,account,sign=1,flow=False):
        by=defaultdict(list)
        for t,i,p in self.postings[account]:
            if flow and t.date<self.start:continue
            c,v=rm.cost_ccy_num(p) if not flow or self.version>=2 else (p.units.currency,p.units.number)
            if c in self.selected.currencies:by[c].append((t,i,p,v))
        result=[]
        for c,values in by.items():
            amount=sum((v for _,_,_,v in values),ZERO)*sign
            result.append(self._member(account,amount*self.selected.rates[c],[(t,i,p) for t,i,p,_ in values],
                                       currency=c,amount=amount))
        return result

    @staticmethod
    def normalize(members,target):
        """Only distribute proven display cents, never a valuation residual."""
        copied=[dict(m,value=money(m['value'])) for m in members]
        tail=money(target)-sum((m['value'] for m in copied),ZERO)
        if abs(tail)>CENT*max(1,len(copied)):return None
        if tail:
            if not copied:return None
            largest=max(range(len(copied)),key=lambda i:abs(members[i]['value']))
            copied[largest]['value']+=tail
        return copied

    def add(self,key,members,target):
        normalized=self.normalize(members,target)
        if normalized is None:self.invalid[key]='source_measure_mismatch'
        else:self.members[key].extend(normalized)

    def balance(self,root,account,l1,group,amount,pieces,*,source_accounts=(),displayed_currencies=(),valuation=None):
        keys=[('bs',root),*[('bs',f'{root}:{kind}') for kind,_,v in pieces if v],
              *[('bs',f'{root}:{kind}:{name}') for kind,name,v in pieces if v]]
        if not account:
            for key in keys:self.invalid[key]='source_identity_unavailable'
            return
        sign=-1 if root=='Liabilities' else 1
        whole = ([member for physical in source_accounts for member in self.whole(physical, sign)
                  if member['currency'] in displayed_currencies] if source_accounts else self.whole(account,sign))
        if money(sum((m['value'] for m in whole),ZERO))!=money(amount):
            for key in keys:self.invalid[key]='source_measure_mismatch'
            return
        # A root is a real whole-account balance, even when a child maturity
        # fraction cannot be traced to a posting subset.
        component=self.components.get(account)
        valid_components=bool(valuation) if valuation is not None else (component is not None and
                          money(sum(component['symbols'].values(),ZERO)+sum(component['currencies'].values(),ZERO))==money(amount))
        tagged=[]
        if valuation:
            for item in valuation:
                member = self._member(account, item["value"], None, kind="fair_value", symbol=item["symbol"],
                                      currency=base_of(self.selected.currencies), amount=item["value"])
                member["owner"] = item["account"]
                tagged.append((item["classification"], group, member))
        elif valid_components:
            scoped=[r for r in reporting_facts.applicable(self.facts,'liquidity',self.selected.cutoff-timedelta(days=1))
                    if r['account']==account]
            override=group if reporting_facts.fiat_claim_group(l1,component,self.selected.rates) else None
            for item in reporting_facts.component_members(component,scoped,override):
                symbol=item['key'];refs=None;native_currency=None;native_amount=None
                if item['field']=='currencies':
                    refs=[(t,i,p) for t,i,p in self.postings[account] if p.cost is None and p.units.currency==symbol]
                    native_currency=symbol;native_amount=sum((p.units.number for _,_,p in refs),ZERO)
                    kind='fiat';ticker=None
                elif account in self.adjustments:
                    kind='fair_value';ticker=symbol;native_currency=base_of(self.selected.currencies);native_amount=item['value']
                else:
                    refs=[(t,i,p) for t,i,p in self.postings[account] if p.cost and p.units.currency==symbol]
                    kind='cost';ticker=symbol
                    native=defaultdict(Decimal)
                    for _,_,p in refs:native[p.cost.currency]+=p.units.number*p.cost.number
                    if len(native)==1:native_currency,native_amount=next(iter(native.items()))
                member=self._member(account,item['value'],refs,kind=kind,symbol=ticker,
                                    currency=native_currency,amount=native_amount)
                tagged.append((item['classification'],item['group'] or group,member))
        nonzero=[p for p in pieces if p[2]]
        if valid_components:
            root_members=[dict(m,liquidity=kind,presentation_group=name) for kind,name,m in tagged]
        elif len(nonzero)==1:
            kind,name,_=nonzero[0]
            root_members=[dict(m,liquidity=kind,presentation_group=name) for m in whole]
        else:
            # At the all-liabilities level the already-proved presentation
            # fractions may be shown, but they are not invented postings or
            # separately enabled partial-maturity drills.
            root_members=[dict(self._member(account,target,None),liquidity=kind,
                               presentation_group=name,label='分类部分') for kind,name,target in nonzero]
        self.add(('bs',root),root_members,amount)
        for kind,name,target in nonzero:
            if valid_components:
                chosen=[m for k,g,m in tagged if k==kind and g==name]
            elif len(nonzero)==1 and money(target)==money(amount):
                chosen=whole
            else:
                # Currency-scoped monetary balances are selectable; partial
                # principal or unproved shared components are deliberately not.
                scoped=[r for r in reporting_facts.applicable(self.facts,'liquidity',self.selected.cutoff-timedelta(days=1))
                        if r['account']==account and r.get('currency')]
                default='current' if l1 in rm.BS_CASH_L1 else 'unknown'
                chosen=[m for m in whole if next((r['classification'] for r in scoped if r['currency']==m['currency']),default)==kind]
            for key in (('bs',f'{root}:{kind}'),('bs',f'{root}:{kind}:{name}')):
                if not chosen or money(sum((m['value'] for m in chosen),ZERO))!=money(target):
                    # Component grouping itself may carry a proven cent tail.
                    if not valid_components or not chosen:
                        self.invalid[key]='partial_component_unproven'
                        continue
                self.add(key,[dict(m,liquidity=kind,presentation_group=name) for m in chosen],target)

    def flow(self,side,group,accounts,expected):
        if not accounts:
            if expected:
                self.invalid[('is','is:'+side)]='source_identity_unavailable'
                self.invalid[('is','is:'+side+':'+group)]='source_identity_unavailable'
            return
        values=[]
        for account in accounts:values+=[dict(m,presentation_group=group) for m in self.whole(account,-1 if side=='inc' else 1,flow=True)]
        if money(sum((m['value'] for m in values),ZERO))!=money(expected):
            self.invalid[('is','is:'+side)]='source_measure_mismatch'
            self.invalid[('is','is:'+side+':'+group)]='source_measure_mismatch'
            return
        for key in (('is','is:'+side),('is','is:'+side+':'+group)):self.add(key,values,expected)

    def spec(self,table,key,value):
        if table not in ('bs','is') or key in ('Equity','balance-check','is:profit') or key.endswith(':rounding'):
            return None,'unsupported_measure'
        ident=(table,key)
        if ident in self.invalid:return None,self.invalid[ident]
        if ident not in self.members:return ([],'empty_scope') if not value else (None,'source_identity_unavailable')
        if table=='bs':
            grouped=defaultdict(list)
            for member in self.members[ident]:grouped[(member['liquidity'],member['presentation_group'])].append(member)
            normalized=[]
            for (kind,group),members in grouped.items():
                source=self.presentation.get(f"{key.split(':')[0]}:{kind}:{group}")
                if source is None:
                    if not money(sum(m['value'] for m in members)):continue
                    return None,'source_identity_unavailable'
                part=self.normalize(members,source['value'])
                if part is None:return None,'source_measure_mismatch'
                normalized+=part
            tail=money(value)-sum((m['value'] for m in normalized),ZERO)
            allowed=self.presentation.get(key+':rounding',{}).get('value',ZERO) if key in ('Assets','Liabilities') else ZERO
            if tail!=money(allowed):return None,'source_measure_mismatch'
            return normalized,None
        normalized=self.normalize(self.members[ident],value)
        return (normalized,None) if normalized is not None else (None,'source_measure_mismatch')


def revision(workspace,selected,selector,table,row,column,signature):
    return digest(dict(version=SCOPE_VERSION,workspace=str(Path(workspace).resolve()),
                       source=str(selected.root.resolve()),month=selected.month,archive=selected.archive,
                       cutoff=selected.cutoff,signature=signature,
                       selector=selector,table=table,row=row,column=column))


def live_revision(workspace, selected, selector, table, row, column, basis):
    return LIVE_SCOPE_PREFIX + digest(dict(
        workspace=str(Path(workspace).resolve()), source=str(selected.root.resolve()),
        archive=selected.archive, cutoff=selected.cutoff, basis=basis,
        selector=selector, table=table, row=row, column=column,
    ))


def capability(workspace,selected,selector,table,key,row,model):
    if table not in ('bs','is') or key in ('Equity','balance-check','is:profit') or row['role']=='check':return None
    members,reason=model.spec(table,key,row['value'])
    enabled=members is not None and bool(row['value'])
    if selected.frozen_revision is None:
        receipt = None  # Bound to the collected source proof by build_view().
    else:
        receipt = FROZEN_SCOPE_PREFIX + digest(dict(
            workspace=str(Path(workspace).resolve()), source=str(selected.root.resolve()),
            archive=selected.archive, cutoff=selected.cutoff, basis=selected.frozen_revision,
            selector=selector, table=table, row=key, column=selected.month))
    return dict(enabled=enabled,kind='balance' if table=='bs' else 'flow',row_id=key,column=selected.month,
                table=table,revision=receipt,title=row['label'],
                **({'reason_code':reason or 'empty_scope'} if not enabled else {}))


def _tree(selected,title,members,target,*,row_id=None):
    rows=[];by_path={}
    def node(path,label,kind,parent,account=None,member=None):
        ident=digest(path)[:20]
        row=dict(id=ident,parent_id=parent,depth=len(path)-1,label=label,kind=kind,account=account,value_cny=0)
        if member is not None:
            row['_value']=member['value'];row['_member']=member
            if member['kind']:row['component_kind']=member['kind']
            if member['symbol']:row['symbol']=member['symbol']
            if member['currency'] and member['amount'] is not None:
                row['native']=dict(currency=member['currency'],amount=str(member['amount']))
            if member['refs'] is not None:
                _,movement=period_balances.movements([(t,p) for t,_,p in member['refs']],
                    date.fromisoformat(selected.month+'-01'),selected.cutoff,selected.currencies,
                    selected.entries,selected.version,account)
                row['movement_cny']={k:num(v) for k,v in movement.items()}
        else:row['_value']=ZERO
        by_path[tuple(path)]=row;rows.append(row);return row
    top=node(['scope'],title,'scope',None)
    for index,m in enumerate(members):
        owner=m['owner'];base=['scope'];parent=top
        if row_id in ('Assets','Liabilities'):
            base+=['liquidity:'+m['liquidity']]
            label={'current':'流动','noncurrent':'非流动','unknown':'待核分类'}[m['liquidity']]+('资产' if row_id=='Assets' else '负债')
            if tuple(base) not in by_path:node(base,label,'category',top['id'])
            parent=by_path[tuple(base)]
        grouped=(row_id in ('Assets','Liabilities','Assets:current','Assets:noncurrent','Assets:unknown',
                            'Liabilities:current','Liabilities:noncurrent','Liabilities:unknown','is:inc','is:exp') or row_id is None)
        if grouped:
            group=m.get('presentation_group') or hierarchy.logical_l1(m['l1']) or m['account'].split(':')[0]
            base+=['group:'+group]
            if tuple(base) not in by_path:node(base,group,'l1',parent['id'])
            parent=by_path[tuple(base)]
        base+=[owner]
        if tuple(base) not in by_path:node(base,selected_name(selected,owner),'l2',parent['id'],owner)
        parent=by_path[tuple(base)]
        if m['symbol']:
            base+=['symbol:'+m['symbol']]
            if tuple(base) not in by_path:node(base,m['symbol'],'l3',parent['id'])
            parent=by_path[tuple(base)]
        label=m.get('label') or {'fiat':'法币余额','cost':'成本','fair_value':'公允价值变动'}.get(m['kind'],m['currency'] or '余额')
        node(base+['member:'+str(index)],label,'component',parent['id'],m['account'],m)
    by_id={r['id']:r for r in rows}
    for row in reversed(rows):
        row['value_cny']=num(row['_value'])
        if row['parent_id']:by_id[row['parent_id']]['_value']+=row['_value']
    top['value_cny']=num(target)
    children=defaultdict(list)
    for row in rows:children[row['parent_id']].append(row)
    ordered=[]
    def emit(row):
        ordered.append({k:v for k,v in row.items() if not k.startswith('_')})
        for child in children[row['id']]:emit(child)
    emit(top)
    return ordered


def selected_name(selected,account):
    l1,l2=rm.cn_map(selected.entries).get(account,('',''))
    return l2 or l1 or account


def _journal(selected,members):
    if any(m['refs'] is None for m in members):return None
    wanted={(id(t),i+1) for m in members for t,i,_ in m['refs']}
    start=date.fromisoformat(selected.month+'-01')
    txns=sorted((t for t in selected.entries if isinstance(t,Transaction) and start<=t.date<selected.cutoff),key=rm.journal_sort_key)
    ids=entries.classify(selected.root,selected.entries, entry_files=selected.files.entry_files)
    journal=rm.journal(selected.entries,rm.cn_map(selected.entries),start,selected.cutoff,ids=ids)
    allowed={(f'{start.year}{start.month:02d}-{seq:04d}',line) for seq,t in enumerate(txns,1)
             for ident,line in wanted if ident==id(t)}
    rows=[r for r in rj.ser_journal(journal) if (r['voucher'],r['line']) in allowed]
    if selected.archive:
        for row in rows:row['editable']=False
    return {'months':[{'m':selected.month,'rows':rows}]} if rows else None




def frozen_scope_payload(selected,model,table,row,column,cap, *, queries, validate_view=True):
    """Same precise scope renderer for a live request and a retained context."""
    value=Decimal(str(row['cells'][column]));members,reason=model.spec(table,row['id'],value)
    if members is None:raise ViewError('该项目无法精确对应原始构成，暂不提供跳转','row_id',422,code='unsupported_scope')
    rows=_tree(selected,row['label'],members,value,row_id=row['id']) if value else []
    actual=sum((m['value'] for m in members),ZERO)
    rounding=money(value)-money(actual)
    payload=dict(schema_version=1,origin=dict(table=table,row_id=row['id'],title=row['label'],column=column,
        period_label=selected.month,as_of=(selected.cutoff-timedelta(days=1)).isoformat(),
        source=selected.kind,archive=selected.archive,revision=cap['revision']),
        measure='closing_balance' if table=='bs' else 'period_flow',currency=base_of(selected.currencies),
        reconcile=dict(expected=num(value),actual=num(actual+rounding),rounding=num(rounding),difference=0,complete=True),
        rows=rows,completeness=dict(complete=True,issues=[]))
    journal=_journal(selected,members) if value else None
    if journal is not None:payload['journal']=journal
    # Tree/version and journal identities read the selected source after build_view.
    # Frozen archive reads depend on that archive, not later live-workspace edits.
    if model.signature is not None and queries.signature(selected.root)!=model.signature:
        raise ViewError('来源账本或报表已有变化，请刷新后再查看','revision',409,code='source_changed')
    if validate_view and model.view_proof is not None:
        try:
            queries.validate_observations('report-view-before-drill', (model.view_proof,))
        except ReadChangedError as exc:
            raise ViewError('来源账本或报表已有变化，请刷新后再查看','revision',409,code='source_changed') from exc
    return payload
