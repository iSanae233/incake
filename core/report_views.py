"""Shared presentation views for HTTP and Excel; old issued amounts stay frozen."""
from core.domain.accounting_policy import CurrencyScope, base_of
from core.contracts.storage_values import ReadChangedError
from core.contracts.read_revision import revision as read_revision
from core.contracts.errors import IncompleteReporting, ViewError
from core.contracts.legacy_hash import correction_digest
from core.number_codec import num
from core.domain.month_review_items import presentation_matters
from core.domain.prepayments import ACCOUNT as SERVICE_PREPAYMENTS
from dataclasses import dataclass
from functools import cached_property
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import re

from core.journal.core.data import Transaction

from core.domain import policy_rules as policy
from core import entry_records as entry_service, notes
from core.contracts import request_memo
from core import rate_trace, reporting_facts, reporting_integrity
from core import report_model as rm
from core.domain.market_prices import exchange_rates, month_end_rates
from core.contracts.archive_paths import is_archive_name
from core.contracts.period import month_last_day
from core.application.ports.report_files import ReportFiles
from core import statement_payloads as rj
from core import report_range as rr
from core import report_scope
ZERO = Decimal(0)
MONTH = re.compile(r'(?!0000)[0-9]{4}-(0[1-9]|1[0-2])')
EQUITY_FLOWS = ('profit', 'owner_in', 'owner_out', 'opening_supplement', 'direct_other', 'translation', 'rounding')
EQUITY_ORDER = tuple('equity:' + item for item in ('opening', *EQUITY_FLOWS, 'expected', 'closing', 'check'))
EQUITY_MOVEMENTS = frozenset('equity:' + item for item in EQUITY_FLOWS)


def request_period(args, available):
    month, first, last, asof = (args.get(k) for k in ('month','from','to','asof'))
    ranged = first is not None or last is not None
    if ranged and (month is not None or asof):
        raise ViewError('单月版本与多月区间不能同时选择', 'month')
    if ranged:
        for key, val in (('from',first),('to',last)):
            if not isinstance(val,str) or not MONTH.fullmatch(val):
                raise ViewError('请选择有效的起止月份', key)
        if first > last:
            raise ViewError('开始月份不能晚于结束月份','from')
        count=(int(last[:4])-int(first[:4]))*12+int(last[5:])-int(first[5:])+1
        if count > rr.MAX_MONTHS:
            raise ViewError(f'一次最多查询{rr.MAX_MONTHS}个月','to')
        span = rr.month_seq(first,last)
    else:
        if month is None:
            month = available[-1] if available else None
        if not isinstance(month,str) or not MONTH.fullmatch(month):
            raise ViewError('请选择有效的月份','month')
        span = [month]
        if asof and not is_archive_name(asof):
            raise ViewError('归档版本应形如v1','asof')
    if not any(m in available for m in span):
        raise ViewError('所选期间没有可用报表','month',404)
    return span, asof, ranged


@dataclass
class Source:
    files: ReportFiles
    root: Path
    month: str
    entries: list
    payload: dict
    archive: str | None = None
    created_at: str | None = None
    _legacy_signature: tuple | None = None
    native_proof: object = None

    @property
    def kind(self): return 'as_issued' if self.archive else 'current'
    @property
    def cutoff(self): return date.fromisoformat(self.payload['cutoff'])
    @cached_property
    def policy_facts(self):
        return self.files.statement_policy(self.root)

    @cached_property
    def currencies(self):
        configured = (self.files.policy_files.currencies(self.root) if self.policy_facts is None
                      else policy.currencies(self.policy_facts))
        if self.archive:
            return CurrencyScope(self.payload.get("rates") or configured, base_of(configured))
        from core.currency_coverage import reporting_currencies
        return reporting_currencies(self.entries, configured, self.cutoff)

    @cached_property
    def equity_technical(self):
        return (self.files.policy_files.technical_equity(self.root) if self.policy_facts is None else
                policy.get("fx.technical_equity", "Equity:FXTranslation", self.policy_facts))

    @cached_property
    def version(self):
        return self.files.accounting_version(self.root)

    @cached_property
    def counterparty_presentation(self):
        return rj.counterparty_presentation_of(self.payload) if self.archive else None

    @cached_property
    def rates(self):
        return exchange_rates(self.entries, self.cutoff, self.currencies)

    @cached_property
    def presentation_facts(self):
        return self.files.presentation_facts(self.root)

    @cached_property
    def frozen_revision(self):
        """Observed financial facts and publication bytes for one issued source."""
        if not self.archive or self.native_proof is None or not self.native_proof.coverage_complete:
            return None
        return report_scope.digest(dict(
            native=self.native_proof.dependencies, policy=self.policy_facts,
            currencies=self.currencies, equity_technical=self.equity_technical,
            accounting_version=self.version, presentation=self.presentation_facts,
            statements=self.payload, issue_created_at=self.created_at,
        ))

    def legacy_signature(self, queries):
        if self._legacy_signature is None:
            self._legacy_signature = queries.signature(self.root)
        return self._legacy_signature


def current_payload(root, month, entries, today=None, *, selected, presentation_only=False):
    return rj.statements_payload(entries,month,today=today,root=root, initial_month=selected.files.first_reporting_month(root),
        ccys=selected.currencies,eq_tech=selected.equity_technical, fixed_currencies=True,
        accounting_version=selected.version,
        allow_empty=selected.files.issued(root,month),
        notes_of=None if presentation_only else lambda m:notes.build(root,m,entries=entries,files=selected.files),
        include_journal=not presentation_only,
        ids_of=lambda es:entry_service.classify(root,es, entry_files=selected.files.entry_files))


def source(root, month, entries, *, queries, archive=None, defaults=False, today=None,
           native_only=False, presentation_only=False, journal_only=False):
    root = Path(root)
    archive = archive or (queries.month_reads.formal_archive(root,month) if defaults else None)
    files = queries.report_files
    if archive:
        frozen, doc = files.issued_source(root, month, archive)
        loaded = queries.load(frozen)
        selected = Source(files, frozen, month, loaded.entries, doc['statements'], archive,
                          doc['created_at'], native_proof=loaded._proof)
    else:
        selected = Source(files, root, month, entries, {"cutoff": rj.cutoff_of(month, today).isoformat()})
    if journal_only:
        return selected
    report_entries = selected.entries
    if native_only:
        from core.currency_coverage import native_balance_basis
        report_entries = native_balance_basis(report_entries, selected.cutoff)
    issues = reporting_integrity.inspect(report_entries, selected.currencies, selected.cutoff, selected.rates,
                                         evidence=True)
    if issues:
        if (not archive and not native_only and month not in rj.months_available(
                entries, root=root, initial_month=files.first_reporting_month(root))
                and not files.issued(root, month)):
            raise ViewError(f'{month} 没有可用的报表', 'month', 404)
        raise currency_failure(root, selected, issues, queries=queries, today=today)
    if not archive and not native_only:
        try:
            selected.payload = current_payload(root, month, entries, today, selected=selected,
                                               presentation_only=presentation_only)
        except rj.NoMonth as exc:
            raise ViewError(str(exc), 'month', 404) from None
    return selected


def currency_failure(root, selected, issues, *, queries, today=None):
    """Describe the same blocked report source to the report and close tasks."""
    today = today or date.today()
    period = selected.month
    as_of = (selected.cutoff - timedelta(days=1)).isoformat()
    issued = bool(selected.archive or queries.month_reads.has_issued(root, period))
    day = month_last_day(period)
    for issue in issues:
        for use in issue['uses']:
            use['fetch'] = None
            if issue['code'] != 'missing_exchange_rate':
                continue
            if issued:
                use['fetch_blocked'] = 'issued'
            elif day > today:
                use['fetch_blocked'] = 'month_open'
            elif use['currency'] in reporting_integrity.legal_tender(day):
                use['fetch'] = {'month': period, 'date': day.isoformat(), 'quote_currency': base_of(selected.currencies)}
    return IncompleteReporting(issues, month=period, archive=selected.archive, as_of=as_of)


def previous_month(month):
    return (date.fromisoformat(month+'-01')-timedelta(days=1)).strftime('%Y-%m')


def comparison(root, selected, entries, available, today=None, *, queries):
    prior = previous_month(selected.month)
    if prior not in available: return None
    if not selected.archive:
        return source(root,prior,entries,queries=queries,today=today)
    bound=comparison_binding(root,selected.month,selected.archive,files=selected.files)
    return source(root,prior,entries,queries=queries,archive=bound,today=today) if bound and selected.files.archive_payload(root,prior,bound) else None


def comparison_binding(root,month,archive,*,files):
    """One binding rule for legacy readers and finite-retention dependency work."""
    prior=previous_month(month)
    manifest=files.manifest(root,month,archive)
    if prior in manifest.get('comparatives',{}):
        bound=manifest['comparatives'][prior]
        return bound
    from datetime import datetime, timezone
    def stamp(s):
        if not s: return None
        try:
            d=datetime.fromisoformat(str(s).replace('Z','+00:00'))
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:return None
    issued=stamp(manifest.get('created_at'))
    candidates=[r for r in files.archives(root,prior)
                if issued and stamp(r['created_at']) and stamp(r['created_at'])<issued]
    if not candidates:return None
    item=max(candidates,key=lambda r:(stamp(r['created_at']),int(r['archive'][1:])))
    return item['archive']


def issue(code,message,accounts=None,severity='warning'):
    out=dict(code=code,message=message,severity=severity)
    if accounts:out['accounts']=sorted(set(accounts))
    return out


def _opening_supplement(entry, start, equity_account, cash_accounts, currencies):
    """Recognize an explicitly booked first-day balance supplement."""
    meta = entry.meta or {}
    if (entry.date != start or meta.get("owner_flow") not in (None, "opening_supplement")
            or (meta.get("owner_flow") != "opening_supplement" and entry.payee != "期初余额补记")
            or len(entry.postings) != 2):
        return False
    if any(not posting.units or posting.cost is not None or posting.price is not None for posting in entry.postings):
        return False
    for asset, offset in (entry.postings, entry.postings[::-1]):
        if (asset.account in cash_accounts and offset.account == equity_account
                and asset.units.currency == offset.units.currency in currencies
                and asset.units.number > 0 and asset.units.number == -offset.units.number):
            return True
    return False


def equity_values(selected):
    ""
    es,ccys=selected.entries,selected.currencies
    start=date.fromisoformat(selected.month+'-01');end=selected.cutoff
    cn=rm.cn_map(es);rs=exchange_rates(es,start,ccys);re=selected.rates
    monthly=month_end_rates(es,ccys,end);tech=selected.equity_technical
    version=selected.version
    opening=rm.balance_sheet(es,cn,start,rs,ccys,monthly,tech,version).equity.total_cny
    closing=Decimal(str(selected.payload['bs']['eq_total']))
    profit=Decimal(str(selected.payload['is']['net']))
    incoming=outgoing=supplement=other=ZERO;unknown=[]
    policy_document = selected.policy_facts
    if policy_document is None:
        policy_document = selected.files.policy_files.optional_projection(selected.root)
    opening_equity = policy.equity_account(policy_document)
    cash_accounts = {account for account, (first, _) in cn.items() if first in rm.BS_CASH_L1}
    for e in es:
        if not isinstance(e,Transaction) or not start<=e.date<end:continue
        opening_supplement = _opening_supplement(e, start, opening_equity, cash_accounts, ccys)
        for p in e.postings:
            if not p.units or not p.account.startswith('Equity:') or p.account==tech:continue
            c,v=rm.cost_ccy_num(p);v=-v*monthly(e.date.strftime('%Y-%m'))[c]
            kind=(e.meta or {}).get('owner_flow')
            if kind=='contribution' and v>=0:incoming+=v
            elif kind=='withdrawal' and v<=0:outgoing+=v
            elif opening_supplement:supplement+=v
            else:other+=v;unknown.append(p.account)
    prior=rm.account_balances(es,start,ccys)
    prior_pnl={c:-sum((b.get(c,ZERO) for a,b in prior.items() if a.startswith(('Income:','Expenses:'))),ZERO) for c in ccys}
    translation=sum((prior_pnl[c]*(re[c]-rs[c]) for c in ccys),ZERO)
    if version>=2:translation=ZERO
    raw_profit=rm.income_statement(es,cn,start,end,re,ccys,version).net_cny
    raw_closing=rm.balance_sheet(es,cn,end,re,ccys,monthly,tech,version).equity.total_cny
    raw_components=dict(opening=opening,profit=raw_profit,owner_in=incoming,owner_out=outgoing)
    if supplement:
        raw_components["opening_supplement"] = supplement
    raw_components["direct_other"] = other
    if version==1:raw_components['translation']=translation
    displayed={k:Decimal(str(num(v))) for k,v in raw_components.items()}
    # Only formatting differences from individually computed exact amounts.
    # A genuinely unexplained identity or changed frozen amount is NOT a tail.
    identity=raw_closing-sum(raw_components.values(),ZERO)
    reproducible=(Decimal(str(num(raw_profit)))==profit and Decimal(str(num(raw_closing)))==closing)
    rounding=(sum((raw_components[k]-displayed[k] for k in raw_components),ZERO)+closing-raw_closing
              if reproducible and abs(identity)<Decimal('0.00000001') else ZERO)
    rounding=Decimal(str(num(rounding)))
    displayed['profit']=profit
    expected=sum(displayed.values(),ZERO)+rounding
    unexplained=closing-expected
    warnings=[]
    if translation:
        warnings.append(issue('legacy_pnl_translation','历史损益换算差异来自现行累计损益折算口径，属于核对桥接，不是OCI或资本交易'))
    if unknown:
        warnings.append(issue('unclassified_direct_equity','直接权益变动性质尚未说明，按实际posting单独保留',unknown))
    if abs(unexplained)>Decimal('.005'):
        warnings.append(issue('unexplained_equity_difference','权益末值存在未解释核对差额，未新增分录填平',severity='error'))
    values=dict(displayed, rounding=rounding,closing=closing,expected=expected,check=unexplained)
    if version < 2:
        warnings.append(issue('legacy_accounting_version','此列保留更正前的损益换算口径，仅作发行原值及更正前对照'))
    return values,warnings


def _drill(root=None,accounts=None,group=None):
    if accounts:return dict(accounts=sorted(set(accounts)),**({'root':root} if root else {}),**({'group':group} if group else {}))
    return {'root':root} if root else None


def ordered_rows(rows):
    """Canonical sibling order and parent-first traversal across monthly unions."""
    by={r['id']:r for r in rows};children={};positions={r['id']:i for i,r in enumerate(rows)}
    def rank(row):
        ident,parent=row['id'],row['parent_id']
        if ident in EQUITY_ORDER:
            return (EQUITY_ORDER.index(ident), 0)
        if parent is None and ident in ('Assets','Liabilities','Equity','balance-check'):
            return (('Assets','Liabilities','Equity','balance-check').index(ident),0)
        if parent in ('Assets','Liabilities'):
            kind=ident.rsplit(':',1)[-1]
            return (('current','noncurrent','unknown','rounding').index(kind),0)
        if parent and parent.startswith(('Assets:','Liabilities:')):
            order=rm.BS_ASSET_ORDER if parent.startswith('Assets:') else rm.BS_LIAB_ORDER
            label=row['label']
            return (order.index(label) if label in order else len(order),label)
        return (positions[ident],0)
    for row in rows:children.setdefault(row['parent_id'] if row['parent_id'] in by else None,[]).append(row)
    output=[]
    def visit(row):
        output.append(row)
        for child in sorted(children.get(row['id'],[]),key=rank):visit(child)
    for row in sorted(children.get(None,[]),key=rank):visit(row)
    return output


def month_rows(selected,scope_models=None, *, unresolved_presentation=None, balance_only=False):
    """Summary rows retain existing issued group/total values, never reissue them."""
    p=selected.payload;cn=rm.cn_map(selected.entries);facts=selected.presentation_facts
    liquidity=reporting_facts.applicable(facts,'liquidity',selected.cutoff-timedelta(days=1))
    result={k:{} for k in ('bs','is','cf','equity')};issues=[]
    rebuild=rm.balance_sheet(selected.entries,cn,selected.cutoff,selected.rates,selected.currencies,
        month_end_rates(selected.entries,selected.currencies),selected.equity_technical,selected.version,
        counterparty_presentation=selected.counterparty_presentation)
    facts_policy = selected.policy_facts
    if facts_policy is None:
        facts_policy = selected.files.policy_files.projection(selected.root)
    as_of = selected.cutoff - timedelta(days=1)
    valuation_entries = (selected.entries if selected.archive else
                         selected.files.valuation_entries(selected.root, selected.month, selected.entries, facts_policy))
    unit_cost = policy.unit_cost(facts_policy, valuation_entries, through=as_of)
    adjustments = {}
    components = reporting_facts.portfolio_components(selected.entries, selected.cutoff, selected.currencies,
                                                      selected.rates, unit_cost, adjustments=adjustments)
    service_parts = reporting_facts.prepaid_service_parts(selected.entries, selected.cutoff, selected.rates)
    liquidity_by_account = {}
    for fact in liquidity:
        liquidity_by_account.setdefault(fact["account"], []).append(fact)
    scope_model=report_scope.Model(selected,cn,facts,components,unit_cost) if scope_models is not None else None
    if selected.archive and selected.version<2:
        issues.append(issue('archive_details_rebuilt','主表保留发行原值；新增分类、权益与明细依归档输入重建，并非当时已经发行的新表'))
    def add(table,key,label,value,role='detail',parent=None,drill=None):
        result[table][key]=dict(label=label,value=Decimal(str(value)),role=role,parent=parent,drill=drill)
    cost_postings = {}
    for txn in selected.entries:
        if isinstance(txn, Transaction) and txn.date < selected.cutoff:
            for posting in txn.postings:
                if posting.units and posting.cost:
                    cost_postings.setdefault(posting.account, []).append(posting)
    # The basic statement omits zero-balance accounts. A proved net-zero
    # adjustment can still change two liquidity subtotals in opposite ways.
    shown_assets = {row.account for group in rebuild.assets for row in group.rows}
    net_zero = {}
    for account, adjustment in adjustments.items():
        if account in shown_assets or account not in cn or not account.startswith("Assets:"):
            continue
        group = rm.bs_asset_group(cn[account][0])
        valuation = reporting_facts.valuation_members(adjustment, ZERO, liquidity_by_account)
        if any(amount for _, _, amount in reporting_facts.valuation_parts(valuation, ZERO, group)):
            net_zero.setdefault(group, []).append(account)
    for side,root,total in (('assets','Assets','a_cny'),('liabs','Liabilities','l_cny')):
        add('bs',root,'资产' if root=='Assets' else '负债',p['bs'][total],'total',drill=_drill(root))
        partitions={k:{} for k in ('current','noncurrent','unknown')}
        shadow = net_zero if side == "assets" else {}
        names = {group["group"] for group in p["bs"][side]}
        groups = [*p["bs"][side], *(dict(group=name, rows=[], sub_cny=0) for name in shadow if name not in names)]
        for g in groups:
            model_groups=rebuild.assets if side=='assets' else rebuild.liabs
            model_group=next((x for x in model_groups if x.name==g['group']),None)
            candidates=list(model_group.rows) if model_group else []
            ordered_match = (model_group is not None and (not selected.archive or any(row.source_accounts for row in candidates))
                             and rj.ser_section([model_group])[0]['rows'] == g['rows'])
            by={};members={}
            embedded = [(r, None) for r in g["rows"]]
            embedded.extend((dict(label=cn[account][1] or account, ccy={}, cny=ZERO), account)
                            for account in shadow.get(g["group"], ()))
            for index, (r, valuation_account) in enumerate(embedded):
                if valuation_account:
                    model_row = None
                elif ordered_match:
                    model_row = candidates[index]
                else:
                    matches=[v for v in candidates if v.label==r['label']]
                    if len(matches)>1:
                        matches=[v for v in matches if num(v.cny)==r['cny'] and rj.ccy_dict(v.ccy)==r['ccy']]
                    model_row = matches[0] if len(matches) == 1 else None
                acc = model_row.account if model_row else valuation_account
                source_accounts = model_row.source_accounts if model_row else ()
                if not acc:issues.append(issue('row_identity_unavailable','该发行行无法唯一定位冻结科目，保留金额并列待核分类'))
                amount=Decimal(str(r['cny']));l1=g['group'] if source_accounts else cn.get(acc,('',''))[0]
                instrument_values={}
                for posting in cost_postings.get(acc, ()):
                    symbol=posting.units.currency
                    instrument_values[symbol]=instrument_values.get(symbol,ZERO)+posting.units.number*posting.cost.number*selected.rates[posting.cost.currency]
                balances = model_row.ccy if ordered_match and model_row is not None else r['ccy']
                adjustment = adjustments.get(acc)
                valuation = None
                if adjustment is not None:
                    valuation = reporting_facts.valuation_members(adjustment, amount, liquidity_by_account)
                    pieces = reporting_facts.valuation_parts(valuation, amount, g["group"])
                elif (acc == SERVICE_PREPAYMENTS and service_parts
                        and sum(service_parts.values(), ZERO).quantize(Decimal(".01")) == amount):
                    current = service_parts.get("current", ZERO).quantize(Decimal(".01"))
                    pieces = [('current', g['group'], current), ('noncurrent', g['group'], amount - current)]
                else:
                    pieces=reporting_facts.presentation_parts(acc,l1,balances,amount,as_of,facts,selected.rates,instrument_values,components.get(acc),g['group'])
                if scope_model is not None:
                    scope_model.balance(root,acc,l1,g['group'],amount,pieces,
                                        source_accounts=source_accounts, displayed_currencies=r['ccy'],
                                        valuation=valuation)
                if adjustment is None and acc not in components and any(f.get('symbol') for f in liquidity if f['account']==acc):
                    issues.append(issue('instrument_intent_only','持有用途仅用于明确标的的可核成本部分；其他标的、现金及共享计量调整未随之分摊',[acc]))
                for kind,name,val in pieces:
                    if not val:continue
                    if unresolved_presentation is not None and kind == 'unknown':
                        row = dict(account=acc, group=l1, label=r['label'], value=val, currencies=balances,
                                   whole=val==amount, row_id=f'{root}:{kind}:{name}')
                        if adjustment is not None:
                            row["valuation"] = valuation
                            row["owners"] = adjustment.owners
                            row["automatic"] = adjustment.automatic
                            if adjustment.automatic and len(adjustment.owners) == 1:
                                row["dedicated_owner"] = adjustment.owners[0]
                            row["owner_names"] = {base: cn.get(base, ('', ''))[1] or base for base in adjustment.owners}
                        else:
                            row["scopes"] = reporting_facts.presentation_scopes(
                                acc, l1, balances, amount, as_of, facts, selected.rates, components.get(acc), g['group'])
                        unresolved_presentation.append(row)
                    bucket=(kind,name)
                    by[bucket]=by.get(bucket,ZERO)+val
                    members.setdefault(bucket,[])
                    if acc:members[bucket].extend(source_accounts or (acc,))
            if len(by)==1:
                # Authoritative stored subtotal; do not sum displayed rounded details.
                by[next(iter(by))]=Decimal(str(g['sub_cny']))
            for (kind,name),val in by.items():
                previous,accounts=partitions[kind].get(name,(ZERO,[]))
                partitions[kind][name]=(previous+val,accounts+members[(kind,name)])
                if kind=='unknown':issues.append(issue('unknown_liquidity','缺少期限或用途依据的项目列待核分类，仍纳入总额',members[(kind,name)]))
        for kind,groups in partitions.items():
            if not groups:continue
            key=f'{root}:{kind}';label={'current':'流动','noncurrent':'非流动','unknown':'待核分类'}[kind]+('资产' if root=='Assets' else '负债')
            amount=sum((v[0] for v in groups.values()),ZERO)
            add('bs',key,label,amount,'subtotal',root,_drill(root,[a for _,accs in groups.values() for a in accs],key))
            for name,(value,accounts) in groups.items():
                add('bs',f'{key}:{name}',name,value,'detail',key,_drill(root,accounts,f'{root}:{name}'))
        subtotal=sum((v['value'] for k,v in result['bs'].items() if v['parent']==root),ZERO)
        tail=Decimal(str(p['bs'][total]))-subtotal
        if tail:add('bs',root+':rounding','分类列示舍入核对',tail,'check',root)
    if balance_only:
        return result, issues
    equity_accounts={posting.account for txn in selected.entries
        if isinstance(txn,Transaction) and txn.date<selected.cutoff
        for posting in txn.postings if posting.account.startswith(('Income:','Expenses:'))
        or (posting.account.startswith('Equity:') and posting.account!=selected.equity_technical)}
    add('bs','Equity','所有者权益',p['bs']['eq_total'],'total',drill=_drill(accounts=equity_accounts,group='bs:equity'))
    add('bs','balance-check','资产负债核对',p['bs']['check'],'check')
    for key,label in (('inc','收入'),('exp','费用')):
        rid='is:'+key
        add('is',rid,label,p['is'][key+'_total'],'total',drill=_drill('Income' if key=='inc' else 'Expenses'))
        model_is=rm.income_statement(selected.entries,cn,date.fromisoformat(selected.month+'-01'),selected.cutoff,selected.rates,selected.currencies,selected.version)
        model_groups=model_is.income if key=='inc' else model_is.expense
        for g in p['is'][key]:
            group=next((v for v in model_groups if v.name==g['group']),None)
            accounts=[r.account for r in group.rows] if group else []
            if scope_model is not None:scope_model.flow(key,g['group'],accounts,Decimal(str(g['cny'])))
            add('is',rid+':'+g['group'],g['group'],g['cny'],'detail',rid,_drill(accounts=accounts,group=rid+':'+g['group']))
    add('is','is:profit','本期净利润',p['is']['net'],'total')
    for idx,r in enumerate(p['cf']):
        kind=rm.CF_ROW_KIND.get(r['label'])
        from core.domain.cashflow import cash_accounts
        drill=_drill(accounts=cash_accounts(selected.entries),group='cf:cash') if kind in ('opening','closing','check','net') else None
        add('cf','cf:'+r['label'],r['label'],r['cny'],'check' if kind=='check' else ('total' if kind in ('opening','closing','net') else 'detail'),drill=drill)
    equity,warn=equity_values(selected);issues+=warn
    titles={'opening':'期初所有者权益','profit':'本期净利润','owner_in':'实际所有者投入','owner_out':'实际所有者提取',
        'opening_supplement':'期初余额补记',
        'direct_other':'直接权益变动（性质待说明）','translation':'历史损益换算差异（更正前口径）',
        'rounding':'列示舍入差异（非账务变动）','expected':'变动后的核对末值','closing':'期末所有者权益','check':'未解释核对差额'}
    for key,val in equity.items():
        add('equity','equity:'+key,titles[key],val,'total' if key in ('opening','closing') else ('check' if key in ('translation','rounding','expected','check') else 'detail'))
    if scope_models is not None:
        scope_model.presentation=result['bs']
        scope_models[selected.month]=scope_model
    return result,issues


def correction_rows(root,month,archive,*,queries):
    """Include exact frozen account rows in a correction impact comparison."""
    if not archive:
        raise ViewError('所选月份没有该归档版本','asof',404)
    selected=source(root,month,[],queries=queries,archive=archive)
    models,issues=month_rows(selected)
    # The reading view intentionally collapses category details. A correction
    # preview must still show a same-L1 reclassification even when every total
    # is unchanged. Reuse the accounting models' real account identities.
    cn=rm.cn_map(selected.entries)
    version=selected.version
    income=rj.is_model(selected.entries,cn,date.fromisoformat(month+'-01'),selected.cutoff,
                               ccys=selected.currencies,accounting_version=version)
    for group in (*income.income,*income.expense):
        for row in group.detail:
            models['is']['is:detail:'+row.account]=dict(label=row.label,value=row.cny,role='detail')
    balance=rj.bs_model(selected.entries,cn,selected.cutoff,ccys=selected.currencies,
                                 eq_tech=selected.equity_technical,
                                 accounting_version=version,
                                 counterparty_presentation=selected.counterparty_presentation)
    for side, groups in (('receivable', balance.assets), ('payable', balance.liabs)):
        for group in groups:
            for row in group.rows:
                prefix = f'bs:detail:{side}:' if row.source_accounts else 'bs:detail:'
                models['bs'][prefix+row.account]=dict(label=row.label,value=row.cny,role='detail')
    return models,issues


def build_view(root, args, entries=None, today=None, *, queries, sources_out=None, scopes_out=None,
               include_review_links=True):
    from core.report_language import requested_locale

    locale = requested_locale(args, ViewError)
    if locale != "en":
        return _observed_view(root, args, entries, today, queries=queries, sources_out=sources_out,
                              scopes_out=scopes_out, include_review_links=include_review_links)

    from core import report_english

    def localized(physical):
        sources = {}
        result = _observed_view(physical, args, entries, today, queries=queries, sources_out=sources,
                                scopes_out=scopes_out, include_review_links=include_review_links)
        if sources_out is not None:
            sources_out.update(sources)
        notes_source = None
        if result["mode"] == "month" and (result["legacy"].get("notes") or {}).get("sections"):
            month = result["month"]
            files = queries.report_files
            selected = sources.get(month)
            # Retained comparisons keep their primary edition available.
            book = selected.root if selected else files.issued_source(physical, month, args["asof"])[0]
            notes_source = english_note_source(files, book, result["legacy"]["notes"])
        return report_english.view(result, notes_source)

    # Keep the accounting proof independent of language-specific reads so
    # the same report capability works before and after changing language.
    try:
        _, view, _ = queries.observe_query(root, "english-report-view", localized)
        return view
    except ReadChangedError as exc:
        raise ViewError('The report source changed. Reload to continue.', 'revision', 409) from exc


def english_note_source(files, book, doc):
    """Read supplemental details from the report's selected policy and asset inputs."""
    facts = files.policy_files.source_pair(book)
    asset_estimates = any(item["kind"] == "estimate_change" and "@" in item["id"]
                          for section in doc["sections"] for item in section["items"])
    return (*facts, files.register_assets(book) if asset_estimates else ())


def _observed_view(root, args, entries, today, *, queries, sources_out, scopes_out, include_review_links):
    sources, scopes = {}, {}
    try:
        physical, result, proof = queries.observe_query(
            root, 'report-view',
            lambda source: _build_view(source, args, entries, today, queries=queries, sources_out=sources,
                                       scopes_out=scopes, include_review_links=include_review_links))
    except ReadChangedError as exc:
        raise ViewError('来源账本已有变化，请刷新后再查看','revision',409) from exc
    if scopes:
        selector = {k: args[k] for k in ('month', 'asof', 'from', 'to') if args.get(k) is not None}
        basis = read_revision((proof,))
        for table in ('bs', 'is'):
            for row in result[table + '_rows']:
                for column, cap in row['drilldowns'].items():
                    if cap is not None and cap['revision'] is None:
                        cap['revision'] = report_scope.live_revision(
                            physical, sources[column], selector, table, row['id'], column, basis)
    if sources_out is not None:
        sources_out.update(sources)
    if scopes_out is not None:
        for model in scopes.values():
            model.view_proof = proof
        scopes_out.update(scopes)
    return result


def _presentation_links(root, selected, unknown, *, queries):
    if not unknown:
        return {}
    month = selected.month
    formal = queries.month_reads.formal_archive(root, month)
    if selected.archive and selected.archive != formal:
        return {}

    def references(rows):
        return [(row_id, matter["id"]) for matter in presentation_matters(month, rows)
                for row_id in matter["row_ids"]]

    # A current calculation after issue can have other open matters. Link
    # only to what the month's currently issued edition actually still shows.
    links = references(unknown)
    if formal and not selected.archive:
        try:
            frozen = source(root, month, (), archive=formal, queries=queries)
        except IncompleteReporting:
            return {}
        except ViewError as exc:
            if exc.status not in (404, 422):
                raise
            return {}
        frozen_unknown = []
        month_rows(frozen, unresolved_presentation=frozen_unknown)
        accepted = {ident for _, ident in references(frozen_unknown)}
        links = [(row_id, ident) for row_id, ident in links if ident in accepted]
    result = {}
    for row_id, ident in links:
        ids = result.setdefault(row_id, [])
        if ident not in ids:
            ids.append(ident)
    return result


def _add_retained_review_links(root, view, *, queries):
    for column in view["columns"]:
        month, archive = column["month"], column.get("archive")
        if not archive or archive != queries.month_reads.formal_archive(root, month):
            continue
        selected = source(root, month, (), archive=archive, queries=queries)
        unknown = []
        month_rows(selected, unresolved_presentation=unknown)
        links = _presentation_links(root, selected, unknown, queries=queries)
        for row in view["bs_rows"]:
            if row["id"] in links:
                row.setdefault("review_issues", {})[column["key"]] = links[row["id"]]


def _build_view(root,args,entries=None,today=None,*,queries,sources_out=None,scopes_out=None,include_review_links=True):
    files=queries.report_files
    context=read_comparison_context(root,args,queries=queries)
    if context:


        view = context['view']
        if include_review_links:
            _add_retained_review_links(root, view, queries=queries)
        return view
    today=today or date.today();root=Path(root)
    frozen_request = bool(args.get('asof') and args.get('month') and not args.get('from') and not args.get('to'))
    if frozen_request:
        entries = []
        available = {archive['month'] for archive in files.archives(root)}
        requested = args['month']
        if requested not in available and files.issued(root, requested):
            available.add(requested)
        available = sorted(available)
    else:
        entries=entries if entries is not None else ([] if args.get('asof') else queries.load(root).entries)
        queries.observe_entries(root, entries)
        available=sorted(set(rj.months_available(entries, root=root, initial_month=files.first_reporting_month(root)))|{m for m in files.known_months(root) if files.issued(root,m)})
        if args.get('asof'):
            available=sorted(set(available)|{a['month'] for a in files.archives(root)})
    span,asof,ranged=request_period(args,available)
    sources={m:source(root,m,entries,queries=queries,archive=asof,defaults=ranged,today=today) for m in span if m in available}
    base = base_of(next(iter(sources.values())).currencies)
    if not ranged:
        chosen=sources[span[0]];previous=comparison(root,chosen,entries,available,today,queries=queries)
        prev=previous_month(chosen.month)
        columns_months=[chosen.month,prev]
        if previous:sources[prev]=previous
        legacy=chosen.payload
    else:
        columns_months=span
        live=lambda m:sources[m].payload
        legacy=rr.range_payload(root,list(sources),live,lambda m,p,s:dict(m=m,cutoff=p['cutoff'],closed=p['closed'],**s),files=files)
        legacy['requested']=dict(zip(('from','to'),(span[0],span[-1])))
        legacy['missing']=[m for m in span if m not in sources]
    if sources_out is not None:sources_out.update(sources)
    columns=[];all_rows={};issues=[];rates=[];monthly_rates=[];scope_models={}
    presentation_links = {}
    for m in columns_months:
        s=sources.get(m)
        version=s.version if s else None
        columns.append(dict(key=m,month=m,label=m,as_of=(s.cutoff-timedelta(days=1)).isoformat() if s else None,
                            source=s.kind if s else 'unavailable',archive=s.archive if s else None))
        if not s:
            issues.append(issue('comparison_unavailable' if not ranged else 'period_unavailable',f'{m}没有可追溯的比较来源',severity='error' if ranged else 'warning'))
            continue
        unknown = [] if include_review_links else None
        all_rows[m],extra=month_rows(s,scope_models,unresolved_presentation=unknown)
        if unknown:
            presentation_links[m] = _presentation_links(root, s, unknown, queries=queries)
        issues += [{**i,'message':f"{m}：{i['message']}"} for i in extra]
        for suffix,cut,label in (('opening',date.fromisoformat(m+'-01'),'期初'),('closing',s.cutoff,'期末')):
            traced=rate_trace.rows(s.entries,cut,s.currencies,f'{m}:{suffix}',f'{m} {label}')
            rates+=traced
            if suffix=='closing' and m in span:
                actual_day=s.cutoff-timedelta(days=1)
                period_label=m if actual_day==month_last_day(m) else f'{m}（截至 {actual_day.isoformat()}）'
                monthly_rates += [{**r,'period':m,'period_label':period_label} for r in traced if r['currency']!=base_of(s.currencies)]
        historic=sorted({mk for (mk,c),v in rm.equity_by_month(s.entries,s.cutoff-timedelta(days=1),s.equity_technical).items() if c!=base_of(s.currencies) and v}
                        |{mk for (mk,c),v in rm.pnl_by_month(s.entries,s.cutoff).items() if version==2 and c!=base_of(s.currencies) and v})
        for hist in historic:
            if hist==m:continue
            rates+=rate_trace.rows(s.entries,month_last_day(hist)+timedelta(days=1),s.currencies,f'{m}:historical:{hist}',f'{m} 历史确认月 {hist}')
    def align(table):
        keys=list(dict.fromkeys(k for m in columns_months if m in all_rows for k in all_rows[m][table]))
        rows=[]
        for key in keys:
            sample=next(all_rows[m][table][key] for m in columns_months if m in all_rows and key in all_rows[m][table])
            vals={m:(all_rows[m][table].get(key,{}).get('value',ZERO) if m in all_rows else None) for m in columns_months}
            total=None
            if ranged and table!='bs':
                known=[m for m in span if m in all_rows]
                if table=='cf':
                    kind=rm.CF_ROW_KIND.get(sample['label'])
                    total=vals[known[0]] if kind=='opening' else vals[known[-1]] if kind in ('closing','check') else sum((vals[m] for m in known),ZERO) if kind in ('flow','net','fx') else None
                elif table=='equity' and key in ('equity:opening','equity:closing','equity:expected','equity:check'):
                    opening=all_rows[known[0]][table]['equity:opening']['value']
                    closing=all_rows[known[-1]][table]['equity:closing']['value']
                    flow=sum((r['value'] for m in known for k,r in all_rows[m][table].items()
                              if k in EQUITY_MOVEMENTS),ZERO)
                    total={'equity:opening':opening,'equity:closing':closing,
                           'equity:expected':opening+flow,'equity:check':closing-opening-flow}[key]
                else:total=sum((vals[m] for m in known),ZERO)
            selector={k:args.get(k) for k in ('month','asof','from','to') if args.get(k) is not None}
            drills={m:(report_scope.capability(root,sources[m],selector,table,key,all_rows[m][table][key],scope_models[m])
                       if m in all_rows and key in all_rows[m][table] else None) for m in columns_months}
            related = {m: presentation_links[m][key] for m in columns_months
                       if table == 'bs' and key in presentation_links.get(m, {})}
            rows.append(dict(id=key,parent_id=sample['parent'],label=sample['label'],role=sample['role'],
                **({'review_issues': related} if related else {}),
                cells={m:num(v) if v is not None else None for m,v in vals.items()},
                cumulative=num(total) if total is not None else None,drilldown=None,
                drilldowns=drills,cumulative_drilldown=None))
        return ordered_rows(rows)
    equity_rows=align('equity')
    if ranged:
        check=next(r['cumulative'] for r in equity_rows if r['id']=='equity:check')
        if check is not None and abs(check)>.011:
            issues.append(issue('range_equity_watermark_difference',f'{span[0]}至{span[-1]}：各月来源水位或更正口径不同，权益累计核对存在差额；未更换发行原值',severity='error'))
    issues=list({(i['code'],i['message'],tuple(i.get('accounts',())),i.get('severity')):i for i in issues}.values())
    result = dict(schema_version=1,mode='range' if ranged else 'month',month=None if ranged else span[0],currency=base,
        **{'from':span[0] if ranged else None,'to':span[-1] if ranged else None},
        legacy=legacy,columns=columns,bs_rows=align('bs'),is_rows=align('is'),cf_rows=align('cf'),equity_rows=equity_rows,
        rates=rates,monthly_rates=monthly_rates,completeness=dict(complete=not any(i.get('severity')=='error' for i in issues),issues=issues))
    if scopes_out is not None:scopes_out.update(scope_models)
    return result


def context_drill_key(table,row,column):
    import json
    return json.dumps([table,row,column],ensure_ascii=False,separators=(',',':'))


def read_comparison_context(root,args,*,queries):
    files = queries.report_files
    if not args.get('asof') or not args.get('month') or args.get('from') or args.get('to'):
        return None
    if not isinstance(args['month'],str) or not MONTH.fullmatch(args['month']):
        raise ViewError('请选择有效的月份','month')
    if not isinstance(args['asof'],str) or not is_archive_name(args['asof']):
        raise ViewError('归档版本应形如v1','asof')
    import copy
    record=files.comparison_record(root,args['month'],args['asof'])
    if record is None:return None
    doc,manifest_digest=record
    if doc.get('manifest_sha256')!=manifest_digest or doc.get('content_sha256')!=correction_digest(doc.get('content')):
        raise ViewError('保留版比较期资料校验未通过，请保留文件后核查','asof',422,code='comparison_context_corrupt')
    content=copy.deepcopy(doc['content'])
    if content.get('version')!=1:raise ViewError('这份比较期资料的格式暂不受支持','asof',422)
    # The retained parent owns its full payload; the context does not duplicate
    # another full journal/notes/workbook set just to keep one comparison.
    content['view']['legacy']=files.archive_payload(root,args['month'],args['asof'])['statements']
    from core import voucher_proofs
    workspace_key = queries.scopes.root_key(root)
    owner=dict(month=args['month'],archive=args['asof'])
    comparison=content['comparison']
    for drill in content['drills'].values():
        for section in (drill.get('journal') or {}).get('months',[]):
            for row in section.get('rows',[]):
                ref=row.get('voucher_ref')
                if ref and (ref['month'],ref['archive'])==(comparison['month'],comparison['archive']):
                    row['voucher_ref']=voucher_proofs.bind(ref,owner,voucher_proofs.proof_key(ref),workspace_key=workspace_key)
    if content['workspace']!=workspace_key:
        for table in ('bs','is','cf','equity'):
            for row in content['view'][table+'_rows']:
                for column,cap in row['drilldowns'].items():
                    if cap is None:continue
                    rev=correction_digest([workspace_key,doc['content_sha256'],table,row['id'],column])
                    cap['revision']=rev
                    key=context_drill_key(table,row['id'],column)
                    if key in content['drills']:content['drills'][key]['origin']['revision']=rev
    return content



def balance_view(root, args, entries=None, today=None, *, queries, selected_source=None):
    def calculate(source):
        if selected_source is not None and selected_source.native_proof is not None:
            request_memo.observe(selected_source.native_proof)
        return _balance_view(source, args, entries, today, queries=queries, selected_source=selected_source)

    try:
        _, result, _ = queries.observe_query(root, 'account-balances', calculate)
        return result
    except ReadChangedError as exc:
        raise ViewError('来源账本已有变化，请刷新后再查看','revision',409,code='source_changed') from exc


def _balance_view(root,args,entries=None,today=None,*,queries,selected_source=None):
    from core import period_balances
    from core.report_language import requested_locale

    locale = requested_locale(args, ViewError)
    files=queries.report_files
    today=today or date.today();root=Path(root)
    entries=entries if entries is not None else ([] if args.get('asof') else queries.load(root).entries)
    queries.observe_entries(root, entries)
    available=sorted(set(rj.months_available(entries, root=root, initial_month=files.first_reporting_month(root)))|{m for m in files.known_months(root) if files.issued(root,m)})
    if args.get('asof'):available=sorted(set(available)|{a['month'] for a in files.archives(root)})
    span,asof,ranged=request_period(args,available)
    journal_only = args.get('journal_only')
    if journal_only is not None:
        if journal_only != '1' or ranged:
            raise ViewError('请选择单月核对凭证', 'journal_only')
        selected = source(root, span[-1], entries, queries=queries, archive=asof, today=today, journal_only=True)
        from_raw = args.get('journal_from', selected.month + '-01')
        try:
            start = date.fromisoformat(from_raw)
            if start.isoformat() != from_raw or start >= selected.cutoff:
                raise ValueError()
        except (TypeError, ValueError) as exc:
            raise ViewError('请选择有效的凭证起始日期', 'journal_from') from exc
        accounts = set(args.getlist('journal_account')) if hasattr(args, 'getlist') else set()
        return {'journal': _journal(selected, start, accounts=accounts, currency=args.get('journal_currency'))}
    if span[-1] not in available:raise ViewError('区间期末月没有可重建的资料','to',404)
    selected=selected_source or source(root,span[-1],entries,queries=queries,archive=asof,defaults=ranged,
                                      today=today,native_only=True)
    start=date.fromisoformat(span[0]+'-01');end=selected.cutoff
    from core.domain.cashflow import cash_accounts
    observed = {ccy for _, ccy, kind in reporting_integrity.monetary_legs(
        selected.entries, cash_accounts(selected.entries), end) if kind in ("units", "cost")}
    currency_options = [*selected.currencies, *sorted(observed - set(selected.currencies))]
    currency=args.get('currency')
    if currency and currency not in currency_options:
        raise ViewError('所选币种不在本期原币余额范围','currency')
    rows,issues=period_balances.build(selected.root,selected.entries,start,end,selected.currencies,
                                      version=selected.version,files=selected.files,currency=currency,q=args.get('q',''),locale=locale)
    label=('依归档输入重建 '+selected.month+'/'+selected.archive if selected.archive else '当前账本输入')
    label+='（历史损益固定）' if selected.version>=2 else '（更正前口径）'
    label+='；整个期间使用同一知识水位'
    if ranged:label+='，不等同拼接各月发行报表'
    if currency or args.get('q'):label+='；关联科目筛选，父项仍为完整口径合计'
    if locale == "en":
        label = f"Reconstructed from {selected.month}/{selected.archive}" if selected.archive else "Current ledger inputs"
        label += ". Historical results use their recognition rates." if selected.version >= 2 else ". Pre-correction translation basis."
        label += " The entire period uses the same source snapshot."
        if ranged:
            label += " Issued months are not combined to produce this view."
        if currency or args.get('q'):
            label += " Filtered accounts are shown; parent totals remain unchanged."
    if locale == "en":
        from core.report_english import issue_text

        issues = [issue_text(item) for item in issues]
        rows = [{**row, "issues": [issue_text(item) for item in row["issues"]]} for row in rows]
    payload=dict(schema_version=1,start=start.isoformat(),end=end.isoformat(),as_of=(end-timedelta(days=1)).isoformat(),
        source=selected.kind,archive=selected.archive,source_label=label,currency=base_of(selected.currencies),currency_options=currency_options,
        rows=rows,completeness=dict(complete=not any(i.get('severity')=='error' for i in issues),issues=issues))
    include=args.get('include_journal')
    if include not in (None,'0','1'):
        raise ViewError('凭证明细选项不正确','include_journal')
    if include=='1':
        cn=rm.cn_map(selected.entries);ident=entry_service.classify(selected.root,selected.entries, entry_files=selected.files.entry_files)
        payload['journal']={'months':[
            {'m':m,'rows':rj.ser_journal(rm.journal(selected.entries,cn,date.fromisoformat(m+'-01'),
                min(end,month_last_day(m)+timedelta(days=1)),ids=ident))}
            for m in rr.month_seq(span[0],span[-1])]}
        if selected.archive:
            for section in payload['journal']['months']:
                for row in section['rows']:row['editable']=False
    return payload


def _journal(selected, start, *, accounts, currency):
    from collections import defaultdict
    from core.domain.cashflow import cash_accounts

    end = selected.cutoff
    cn = rm.cn_map(selected.entries)
    ident = entry_service.classify(selected.root, selected.entries, entry_files=selected.files.entry_files,
                                  include_refs=selected.archive is None)
    cash = cash_accounts(selected.entries)
    by_month = defaultdict(list)
    for entry in selected.entries:
        if isinstance(entry, Transaction) and start.replace(day=1) <= entry.date < end:
            by_month[entry.date.strftime('%Y-%m')].append(entry)

    def matches(txn):
        if txn.date < start:
            return False
        return not currency or any(ccy == currency and (not accounts or account in accounts)
                                   for account, ccy, _ in reporting_integrity.monetary_legs((txn,), cash))

    months = []
    for month, entries in sorted(by_month.items()):
        left = date.fromisoformat(month + '-01')
        right = min(end, month_last_day(month) + timedelta(days=1))
        journal = rm.journal(entries, cn, left, right, ids=ident, include=matches)
        rows = [row for row in rj.ser_journal(journal) if not accounts or row['acct'] in accounts]
        if selected.archive:
            for row in rows:
                row['editable'] = False
        if rows:
            months.append({'m': month, 'rows': rows})
    return {'months': months}
