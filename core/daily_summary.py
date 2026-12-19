"""One read-only date view for Overview and Spending; no close or write calls."""
from core.domain.accounting_policy import base_of
from core.application.query_scope import observe_publication
from core.number_codec import num
from core.presentation_amounts import currency_amount
from collections import Counter, defaultdict
from core.domain.daily_activity import aggregate
from datetime import date,timedelta
from decimal import Decimal
from types import SimpleNamespace
from functools import partial
from itertools import groupby
from pathlib import Path
import re

from core.journal.core.data import Transaction
from core.application import actual_cash_views, chart_source
from core.contracts.read_revision import revision as read_revision
from core.contracts.storage_values import ReadChangedError
from core.domain import accounting_policy
from core import daily_period,daily_view,reporting_integrity,entry_records as entry_service,review_inputs
from core.application import month_status, saved_review
from core import chart_geometry, chart_semantic, register_view, transaction_feed
from core.transaction_view import descriptive_fields
from core import report_model as rm
from core.domain.cashflow import cash_accounts
from core.domain.report_totals import account_balance_series
from core.domain.market_prices import exchange_rates
from core.contracts.period import month_last_day
from core.domain.market_prices import price_at, price_map
from core import statement_payloads as rj
from core.report_views import ViewError

ZERO=Decimal(0)
METRICS=('income','expense','surplus','profit')
VIEW_VERSION=4


def reliable_boundaries(root,first,*,policy_files):
    """An explicit whole-book genesis outranks isolated pre-opening holdings."""
    genesis=policy_files.amendments(root)["genesis"]
    month=(genesis or {}).get('month')
    if isinstance(month,str) and re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])',month):
        start=date.fromisoformat(month+'-01')
        return max(first,start-timedelta(days=1)) if first else None,max(first,start) if first else None
    return first,first


def _empty_holdings():
    return dict(total=0,pnl=0,market=[],snapshot=[],dust_n=0,dust_v=0,cost_measured_n=0)


def valuation_missing(entries,cutoff,pol,ccys,rates):
    prices=price_map(entries);missing=set();mixed=set()
    through = cutoff - timedelta(days=1)
    for account,(quote,_) in accounting_policy.unit_cost(pol, entries, through=through).items():
        cost_only=account.startswith('Assets:Intangible') and accounting_policy.crypto_measurement(pol)=='cost'
        held=defaultdict(Decimal);costs=defaultdict(set)
        for txn in entries:
            if not isinstance(txn,Transaction) or txn.date>=cutoff:continue
            for p in txn.postings:
                if p.account==account and p.units:
                    held[p.units.currency]+=p.units.number
                    if p.cost:costs[p.units.currency].add(p.cost.currency)
        for symbol,quantity in held.items():
            if not quantity or symbol in ccys:continue
            if len(costs[symbol])>1:mixed.add(symbol)
            if not cost_only and (price_at(prices,symbol,quote,through) is None
                                  or not rates.get(quote)):missing.add(symbol)
    return sorted(missing),sorted(mixed)


def _incomplete_stock_sides(issues):
    """A missing monetary basis invalidates its recorded asset or liability side."""
    return {
        prefix
        for issue in issues
        for account in issue.get('accounts', [])
        for prefix in ('Assets:', 'Liabilities:')
        if account.startswith(prefix)
    }


def _stock_values(root, entries, cn, as_of, ccys, *, files):
    cutoff = as_of + timedelta(days=1)
    from core.currency_coverage import reporting_currencies
    ccys = reporting_currencies(entries, ccys, cutoff)
    rates = exchange_rates(entries, cutoff, ccys)
    issues = reporting_integrity.inspect(entries, ccys, cutoff, rates)
    affected = _incomplete_stock_sides(issues)
    bs = rj.bs_model(entries, cn, cutoff, ccys=ccys, eq_tech=files.policy_files.technical_equity(root),
                     accounting_version=files.accounting_version(root))
    assets = None if 'Assets:' in affected else bs.assets_cny
    liabilities = None if 'Liabilities:' in affected else bs.liabs_cny
    return bs, rates, issues, assets, liabilities


def stock_at(root,entries,cn,as_of,first,ccys,*,queries,details=True,charts=None,chart_period=None):
    available=as_of is not None and first is not None and as_of>=first
    as_of_text = as_of.isoformat() if as_of else None
    empty=dict(as_of=as_of_text,status='unavailable',assets=None,liabilities=None,net=None,
               change=None,debt=None,check=None,pools=None,expo=None,holdings=None,registers=None,
               valuation=dict(status='unavailable',reason_code='before_ledger' if as_of else 'empty_ledger',missing_symbols=[]))
    if charts:
        empty['expo'] = chart_semantic.exposure(charts, None, chart_period, as_of_text, base=base_of(ccys))
    if not available:return empty
    cutoff = as_of + timedelta(days=1)
    bs, rates, issues, assets, liabilities = _stock_values(root, entries, cn, as_of, ccys, files=queries.report_files)
    known=assets is not None and liabilities is not None
    result={**empty,'status':'available' if known else 'unavailable',
            'assets':num(assets) if assets is not None else None,
            'liabilities':num(liabilities) if liabilities is not None else None,
            'net':num(assets-liabilities) if known else None,
            'debt':num(liabilities/assets*100) if known and assets else None,
            'check':num(bs.check_cny) if not issues else None}
    if not details:return result
    missing,mixed=valuation_missing(entries,cutoff,queries.report_files.policy_files.projection(root),ccys,rates)
    if issues or missing or mixed:
        result['valuation']=dict(status='unavailable',reason_code='missing_price' if missing else 'ambiguous_cost_basis' if mixed else 'incomplete_book_rates',missing_symbols=sorted(set(missing+mixed)))
    else:
        try:
            registers=register_view.registers_payload(root,entries,cn,as_of.strftime('%Y-%m'),rates,cutoff=cutoff,
                                                      last_closed=month_status.last_closed_month(root, queries=queries),
                                                      files=queries.report_files)
        except register_view.RegisterUnavailable:
            result['valuation']=dict(status='unavailable',reason_code='fixed_register_unallocated',missing_symbols=[])
        else:
            holdings=register_view.split_holdings(registers['unit'],registers['snap'],ccys)
            result.update(valuation=dict(status='available',reason_code=None,missing_symbols=[]),holdings=holdings,
                          registers=registers,pools=register_view.build_pools(bs,registers['unit']))
    if known:
        exposure = chart_semantic.currency_positions(bs, ccys, rates, observed_only=bool(charts))
        result['expo'] = (chart_semantic.exposure(charts, exposure, chart_period, as_of_text, base=base_of(ccys))
                          if charts else chart_geometry.diverging([(currency, value) for currency, value in exposure if value]))
    return result


def _trend_values(entries,cn,start,end,first,ccys):
    if first is None or end<first:return
    start=max(start,first);days=(end-start).days+1
    if days<=62:dates=[start+timedelta(days=i) for i in range(days)]
    else:
        dates=[start];m=start.replace(day=1)
        while m<=end:
            last=month_last_day(m.strftime('%Y-%m'))
            if start<=last<=end:dates.append(last)
            m=last+timedelta(days=1)
        dates.append(end)
        if len(dates)>120:
            dates=[dates[round(i*(len(dates)-1)/119)] for i in range(120)]
    from core.currency_coverage import reporting_currencies

    stamps = sorted(set(dates))
    cutoffs = [stamp + timedelta(days=1) for stamp in stamps]
    selections = [(cutoff, reporting_currencies(entries, ccys, cutoff)) for cutoff in cutoffs]
    for stamp, (cutoff, currencies), balances in zip(
            stamps, selections, account_balance_series(entries, selections), strict=True):
        rates = exchange_rates(entries, cutoff, currencies)
        issues = reporting_integrity.inspect(entries, currencies, cutoff, rates)
        if _incomplete_stock_sides(issues):
            yield stamp.isoformat(), None
            continue
        assets, liabilities, _, _ = rm.balance_sheet_sections(entries, cn, cutoff, rates, currencies, balances)
        _, _, assets_cny = assets
        _, _, liabilities_cny = liabilities
        yield stamp.isoformat(), assets_cny - liabilities_cny


def _trend(entries, cn, start, end, first, ccys):
    points = []
    for stamp, net in _trend_values(entries, cn, start, end, first, ccys):
        if net is None:
            if points:
                return None
            continue
        points.append((stamp, Decimal(str(num(net)))))
    return chart_geometry.linechart(points) if points else None


def _book_net_with_rates(entries, day, currencies, rates):
    """Translate closing book balances at an explicit FX basis, including booked lot costs."""
    cutoff = day + timedelta(days=1)
    sides = ('Assets:', 'Liabilities:')
    issues = reporting_integrity.inspect(entries, currencies, cutoff, rates)
    if any(account.startswith(sides) for issue in issues for account in issue['accounts']):
        return None
    balances = rm.account_balances(entries, cutoff, currencies)
    return sum((rm.to_cny(units, rates, currencies)
                for account, units in balances.items() if account.startswith(sides)), ZERO)


def _comparable_trend(entries, cn, start, end, first, ccys):
    """Keep the whole affected month on one FX basis and disclose its reference date."""
    from core.currency_coverage import reporting_currencies

    observations = _trend_values(entries, cn, start, end, first, ccys)
    points, translated = [], []
    for month, observations_in_month in groupby(observations, key=lambda row: row[0][:7]):
        readings = list(observations_in_month)
        if readings[-1][1] is not None and any(net is None for _, net in readings):
            reference = min(month_last_day(month), end)
            cutoff = reference + timedelta(days=1)
            currencies = reporting_currencies(entries, ccys, cutoff)
            rates = exchange_rates(entries, cutoff, currencies)
            compared = [(stamp, net if stamp == reference.isoformat()
                         else _book_net_with_rates(entries, date.fromisoformat(stamp), currencies, rates))
                        for stamp, net in readings]
            if any(before is None and after is not None
                   for (_, before), (_, after) in zip(readings, compared)):
                readings = compared
                translated.append(reference.isoformat())
        points.extend((stamp, stamp, net) for stamp, net in readings)
    note = None
    if len(translated) == 1:
        note = f"{translated[0][:7]} 的每日账面净资产按截至 {translated[0]} 的汇率折算。"
    elif translated:
        note = "缺少日汇率的月份按各月所选期间末日的汇率折算。"
    return points, note


def _noncash_rows(root, entries, cn, period, aggregate_result, ccys, cash, ident=None, *, queries):
    """Only missing contributors; no invented bank leg or quantity rounding."""
    if ident is None:
        ident = entry_service.classify(root, entries, entry_files=queries.entry_files)
    names=review_inputs.account_names(root)
    from core.application import account_setup as setup
    channels=setup.channel_by_account(root)
    rows=[];refs={};seen=set();overrides={}
    for txn in entries:
        if (not isinstance(txn,Transaction) or txn.flag=='P' or period['from'] is None
                or not period['from']<=txn.date.isoformat()<=period['to']
                or any(p.units and p.units.number and p.account in cash for p in txn.postings)):
            continue
        rates=aggregate_result['rates'][txn.date.strftime('%Y-%m')]
        effect=daily_view.income_statement([txn],cn,txn.date,txn.date+timedelta(days=1),rates,ccys)
        if not (effect.income_cny or effect.expense_cny):continue
        info=ident.get(id(txn)) or dict(id=None,source='other',month=txn.date.strftime('%Y-%m'))
        tid=info['id'];month=info['month']
        if tid and tid in seen:continue
        if tid:seen.add(tid)
        if month not in overrides:overrides[month]=saved_review.read_overrides(root,month)
        override=overrides[month].get(tid or '')
        view=entry_service.view(root,tid,month,txn,info['source'],override, queries=queries)
        from core import voucher_annotations
        annotation=voucher_annotations.current(root,view['voucher_ref'],txn,override, queries=queries)
        note=(annotation['value'] if annotation['revision']!='0' else
              view['note'] if info['source']=='manual' else entry_service.effective_note(txn,override))
        asset=[p for p in txn.postings if p.units and p.units.number and p.account.startswith('Assets:')]
        funding=asset or [p for p in txn.postings if p.units and p.units.number and p.account.startswith('Liabilities:')]
        representative=(funding or [p for p in txn.postings if p.units and p.units.number])[0]
        account_ids = sorted({p.account for p in funding})
        account = account_ids[0] if len(account_ids) == 1 else None
        kind='inc' if effect.income_cny else 'exp'
        editable=bool(tid and info['source']=='bill' and 'note' in entry_service.bill_fields_for(txn)
                      and (root/'review'/f'{month}.yaml').is_file()
                      and (root/'ledger'/f'extracted-{month}.bean').is_file())
        row=dict(date=txn.date.isoformat(),ym=txn.date.strftime('%Y-%m'),who=(txn.payee or txn.narration or '非现金记账')[:24],
                 sub=(txn.narration or '')[:32] if txn.payee else '',payee=txn.payee or '',narration=txn.narration or '',
                 channel=(txn.meta or {}).get('payment_method',''),channel_id=channels.get(account),
                 chip=view['category_cn'] or ('非现金收入' if kind=='inc' else '非现金支出'),kind=kind,
                 account_ids=account_ids,account='、'.join(names.get(key,key) for key in account_ids),
                 amt=float(representative.units.number),ccy=representative.units.currency,
                 amt_cny=None,period_amt_cny=None,tags=' '.join(sorted(txn.tags or ())),
                 **descriptive_fields(txn),**entry_service.category_facets(txn,names),
                 id=tid,source=info['source'],version=view['version'],editable=editable,editable_fields=['note'] if editable else [],
                 closed_month=month_status.is_closed(root, month, queries=queries),
                 transaction_kind=view['transaction_kind'],allowed_actions=['edit_note'] if editable else [],
                 confirmation_target=view['confirmation_target'],repayment_breakdown=view['repayment_breakdown'],
                 note=note,is_noncash=True,
                 daily_effect=dict(income=num(effect.income_cny),expense=num(effect.expense_cny),included=True))
        if asset:
            row['asset_changes']=[dict(account=p.account,account_cn=names.get(p.account,p.account),currency=p.units.currency,
                                       amount=format(p.units.number,'f'),direction='in' if p.units.number>0 else 'out') for p in asset]
        rows.append(row);refs[id(row)]=txn
    return rows,refs


def _account_labels(keys, cn, identities):
    """Qualify homonyms only. Ambiguous ownership never supplies a nickname or tail."""
    owners = defaultdict(list)
    for identity in identities:
        for key in identity['beancount_accounts']:
            owners[key].append(identity)
    labels, details = {}, {}
    for key in keys:
        group, label = cn.get(key, ('', ''))
        owner = owners[key][0] if len(owners[key]) == 1 else None
        if owner and owner['renamed']:
            label = owner['name']
        labels[key] = label or key
        tail = owner['source'].get('tail') if owner else None
        details[key] = tail or group or key.rsplit(':', 1)[-1]
    names = Counter(labels.values())
    qualified = Counter((name, details[key]) for key, name in labels.items())
    for key, name in labels.items():
        if names[name] > 1:
            suffix = details[key] if qualified[name, details[key]] == 1 else key
            labels[key] = f'{name}（{suffix}）'
    return labels


def _transactions(root,entries,cn,period,aggregate_result,ccys,args,*,cached,queries,ident=None,identities=()):
    refs = {}
    if ident is None:
        ident = entry_service.classify(root, entries, entry_files=queries.entry_files)
    # The legacy cash amount remains realtime even when this view selects old dates.
    all_rows = transaction_feed.all_feed_rows(
        root, entries, cn, cached=cached, rate_cutoff=date.today() + timedelta(days=1),
        first_date=date.min, transaction_map=refs, ident=ident, queries=queries,
        own_scope=aggregate_result.get('own_funds'),
    )
    cash=cash_accounts(entries)
    actual = aggregate_result.get('transactions')
    if actual is None:
        extra,extra_refs=_noncash_rows(root, entries, cn, period, aggregate_result, ccys, cash, ident, queries=queries)
        replaced={id(txn) for txn in extra_refs.values()}
        all_rows=[r for r in all_rows if id(refs[id(r)]) not in replaced]+extra
        refs.update(extra_refs)
    else:
        all_rows = [row for row in all_rows if (effect := actual.get(id(refs[id(row)])))
                    and not effect['opening'] and not effect['authorization_only']]
    all_rows.sort(key=lambda r:r['date'],reverse=True)
    lo,hi=period['from'],period['to']
    rows=[r for r in all_rows if lo is not None and lo<=r['date']<=hi]

    # Keep the legacy name filter for older clients. New readers select an exact
    # ledger account, even when both sides of a transfer have the same label.
    account_keys = {key for row in rows for key in row['account_ids']}
    # Keep the selected scope visible even in a period with no matching activity.
    ledger_keys = {key for key in cn if key.startswith(('Assets:', 'Liabilities:'))}
    if args.get('account_id') in ledger_keys:
        account_keys.add(args['account_id'])
    names = {key: cn.get(key, ('', ''))[1] or key for key in account_keys}
    account_labels = _account_labels(ledger_keys | account_keys, cn, identities)
    facets=dict(months=sorted({r['ym'] for r in rows},reverse=True),
                accounts=sorted(set(names.values())),
                account_options=[dict(value=key, label=account_labels[key]) for key in sorted(account_keys, key=account_labels.get)])
    kind,account,needle=args.get('kind',''),args.get('account',''),args.get('q','').strip().casefold()
    if kind:
        if actual is None or kind not in ('inc', 'exp', 'mut'):
            rows=[r for r in rows if r['kind']==kind]
        elif kind == 'mut':
            rows=[r for r in rows if not actual[id(refs[id(r)])]['movements'] and not actual[id(refs[id(r)])]['unresolved']]
        else:
            rows=[r for r in rows if actual[id(refs[id(r)])]['income' if kind=='inc' else 'expense']]
    if account_id := args.get('account_id'):
        rows = [r for r in rows if account_id in r['account_ids']]
    elif account:
        rows = [r for r in rows if any(names[key] == account for key in r['account_ids'])]
    if needle:
        def searchable(row):
            recorded = [str(row.get(key) or '') for key in
                        ('who', 'sub', 'chip', 'channel', 'account', 'payee', 'narration', 'display_narration', 'display_title')]
            recorded.extend(account_labels[key] for key in row['account_ids'])
            if actual is not None:
                recorded.extend(movement.get('counterparty_name', '')
                                for movement in actual[id(refs[id(row)])]['movements'])
            return ' '.join(recorded).casefold()

        rows = [row for row in rows if needle in searchable(row)]
    def integer(field,default):
        raw=str(args.get(field,default))
        if not re.fullmatch(r'[1-9][0-9]*',raw):raise ViewError('分页数量必须是正整数',field,code='invalid_pagination')
        return int(raw)
    page=integer('page',1);size=min(integer('size',transaction_feed.PAGE_SIZE),200);total=len(rows)
    chosen=[dict(r) for r in rows[(page-1)*size:page*size]]
    for result,original in zip(chosen,rows[(page-1)*size:page*size]):
        result['account'] = '、'.join(account_labels[key] for key in result['account_ids'])
        txn=refs[id(original)];rates=aggregate_result['rates'][txn.date.strftime('%Y-%m')]
        if actual is not None:
            effect = actual[id(txn)]
            shown = actual_cash_views.display_totals(effect)
            income, expense = effect['income'], effect['expense']
            if effect.get('counterparty_title'):
                result['display_title'] = effect['counterparty_title']
            labels = {m['category'] for m in effect['movements']}
            movements = [{**m, 'account_cn': account_labels[m['account']]} if m['account'] in account_labels else m
                         for m in effect['movements']]
            result.update(period_amt_cny=None if effect['unresolved'] else num(shown['surplus']), cash_movements=movements,
                          cash_unresolved=effect['unresolved'],
                          **({'cash_unresolved_amounts': effect['pending']} if effect['unresolved'] else {}),
                          daily_effect=dict(income=num(shown['income']),expense=num(shown['expense']),included=bool(income or expense)),
                          kind='inc' if income and not expense else 'exp' if expense and not income else 'mut',
                          chip=next(iter(labels)) if len(labels)==1 else '组合收付' if labels else
                               '待核收付' if effect['unresolved'] else
                               '投资资产转换' if effect['investment_exchange'] else '内部划转与换汇')
            continue
        value=None if result.get('is_noncash') else transaction_feed.feed_cash_cny(txn,cash,rates)
        projection=daily_view.income_statement([txn],cn,txn.date,txn.date+timedelta(days=1),rates,ccys)
        result.update(period_amt_cny=num(value) if value is not None else None,
                      daily_effect=dict(income=num(projection.income_cny),expense=num(projection.expense_cny),
                                        included=bool(projection.income_cny or projection.expense_cny)))
    return dict(total=total,page=page,size=size,pages=max((total+size-1)//size,1),rows=chosen,facets=facets,
                date_range=dict(zip(('from','to'),(lo,hi))))


def diagnostics(root,loaded,cn,through,first,*,policy_files):
    if through is None:return dict(bal_errs=0,checked_through=None,nonnegative=None)
    count=sum(1 for error in loaded.balance_error_details
              if getattr(getattr(error,'entry',None),'date',date.max)<=through)
    nonnegative=None
    if first is not None and through>=first:
        from core import accounting_audit as audit
        nonnegative=audit.negative_diagnostics(loaded.entries,through,root=root,
            pol=policy_files.projection(root),cn=cn,policy_files=policy_files)
    return dict(bal_errs=count,checked_through=through.isoformat(),nonnegative=nonnegative)


@observe_publication
def build(root, args, *, queries, today=None):
    try:
        physical, payload, proof = queries.observe_query(
            root, 'daily-summary', lambda source: _build(source, args, today=today, queries=queries))
    except ReadChangedError as exc:
        raise ViewError('账本已有变化，请刷新后再查看','revision',409,code='source_changed') from exc
    facts = [str(physical), read_revision((proof,)), payload['period'], VIEW_VERSION]
    if basis := payload['flow'].get('basis'):
        facts.extend((basis, actual_cash_views.VERSION))
    revision = chart_semantic.digest(facts)
    payload['source']['revision'] = revision
    if 'transactions' in payload:
        payload['transactions']['source_revision'] = revision
    return payload


def _legacy_actual_chart(sources, sinks, presented, base):
    """Keep the legacy wire's coordinates but show the same cents as the semantic chart."""
    balance = abs(presented['surplus'])
    if not balance:
        sources = [(k, v) for k, v in sources if k != '动用存量资金']
        sinks = [(k, v) for k, v in sinks if k != '结余留存']
    chart = chart_geometry.sankey(
        [(k, v, daily_view.SANKEY_SRC_COLORS.get(k, 'cat-6')) for k, v in sources],
        [(k, v, daily_view.SANKEY_SINK_COLORS.get(k, 'cat-6')) for k, v in sinks])
    if chart:
        chart['hub'].update(label='实际收付',
            v=currency_amount(max(presented['income'], presented['expense']), base, grouped=True))
        for side, items in (('left', sources), ('right', sinks)):
            for node, (label, value) in zip(chart[side], items):
                shown = balance if label in ('动用存量资金', '结余留存') else value
                node['v'] = currency_amount(shown, base, grouped=True)
    return chart


def _build(root, args, *, queries, today=None):
    today=today or date.today()
    root=Path(root)
    semantic = chart_semantic.requested(args)
    allowed={'period','date_from','date_to','include_transactions','kind','account','account_id','q','page','size','chart_schema','basis'}
    if hasattr(args,'getlist'):
        for field in args:
            if len(args.getlist(field))>1:raise ViewError('每个日期选项只能提供一次',field,code='invalid_period')
    extra=set(args)-allowed
    if extra:raise ViewError('不支持的日期视图选项',sorted(extra)[0],code='invalid_period')
    basis = args.get('basis')
    if basis not in (None, actual_cash_views.BASIS):
        raise ViewError('不支持的收付口径','basis',code='invalid_period')
    include=args.get('include_transactions')
    if include not in (None,'0','1'):raise ViewError('流水选项不正确','include_transactions',code='invalid_period')
    if args.get('account') and args.get('account_id'):
        raise ViewError('请选择一种账户筛选方式','account_id',code='invalid_period')
    if include!='1' and any(k in args for k in ('kind','account','account_id','q','page','size')):
        raise ViewError('请先选择显示流水','include_transactions',code='invalid_period')
    loaded=queries.load(root);entries=loaded.entries
    charts = chart_source.observe(root, (loaded._proof,), queries=queries) if semantic else None
    try:period=daily_period.select(entries,args,today)
    except daily_period.PeriodError as exc:raise ViewError(str(exc),exc.field,code='invalid_period') from None
    cn=rm.cn_map(entries);ccys=queries.report_files.policy_files.currencies(root);version=queries.report_files.accounting_version(root)
    first=date.fromisoformat(period['data_bounds']['first']) if period['data_bounds']['first'] else None
    stock_first,flow_first=reliable_boundaries(root,first,policy_files=queries.report_files.policy_files)
    start=date.fromisoformat(period['from']) if period['from'] else today
    last=date.fromisoformat(period['to']) if period['to'] else today
    end=last+timedelta(days=1)
    ident = None
    if basis:
        from core.account_identity import generate
        from core.review_inputs import account_catalog

        cards = queries.report_files.ledger_assets(root)
        if any(card.get('source_item') for card in cards):
            ident = entry_service.classify(root, entries, entry_files=queries.entry_files)
        asset_labels = actual_cash_views.durable_payment_labels(entries, cn, cards, ident or {}, base_of(ccys))
        counterparties = actual_cash_views.counterparty_labels(
            account_catalog(root, policy_files=queries.report_files.policy_files))
        identities = generate(root)
        accounting = partial(actual_cash_views.aggregate, identities=identities, asset_labels=asset_labels,
                             counterparties=counterparties)
    else:
        identities = ()
        accounting = aggregate
    flow = accounting(entries, cn, start, end, ccys, version)
    presented = actual_cash_views.display_totals(flow) if basis else flow
    days=period['days'];income,expense=presented['income'],presented['expense']
    categories=lambda side:[dict(name=g.name,v=num(g.cny),**({'children':[dict(name=r.label,v=num(r.cny)) for r in g.detail if r.cny]} if side=='expense' else {}))
                            for g in getattr(flow['model'],side) if g.cny]
    cf=SimpleNamespace(rows=[SimpleNamespace(label=name+'现金流量净额',cny=value) for name,value in flow['cashflow'].items()])
    chart_period = chart_semantic.period_key(period['from'], period['to'])
    if basis:
        sources, sinks = actual_cash_views.chart_totals(flow)
        sankey = (chart_semantic.flow(charts, sources, sinks, chart_period, period['to'], '实际收付',
                                      cash_categories=True, cash_surplus=presented['surplus'], base=base_of(ccys)) if charts else
                  _legacy_actual_chart(sources, sinks, presented, base_of(ccys)))
    elif charts:
        sources, sinks = daily_view.cash_flow_totals(flow['model'], cf, signed_categories=True)
        sankey = chart_semantic.flow(charts, sources, sinks, chart_period, period['to'], '所选期间资金', base=base_of(ccys))
    else:
        sankey=daily_view.build_sankey_data(flow['model'],cf,signed_categories=True)
        if sankey:sankey['hub']['label']='所选期间资金'
    stock = stock_at(root, entries, cn, last if period['to'] else None, stock_first,
                     ccys, charts=charts, chart_period=chart_period, queries=queries)
    if period['from'] and stock_first and start>stock_first:
        prior=stock_at(root,entries,cn,start-timedelta(days=1),stock_first,ccys,details=False,queries=queries)
        if stock['net'] is not None and prior['net'] is not None:stock['change']=num(Decimal(str(stock['net']))-Decimal(str(prior['net'])))
    metrics={key:dict(previous=None,delta=None,pct=None) for key in METRICS}
    comparison=dict(status='not_applicable' if period['mode']=='all' else 'unavailable',**{'from':None,'to':None},reason_code='all_time' if period['mode']=='all' else 'before_ledger',metrics=metrics)
    if period['mode']!='all' and days and flow_first:
        try:previous_start=start-timedelta(days=days)
        except OverflowError:previous_start=None
        if previous_start is not None and previous_start>=flow_first:
            previous=accounting(entries,cn,previous_start,start,ccys,version)
            previous_presented = actual_cash_views.display_totals(previous) if basis else previous
            comparison.update(status='available',**{'from':previous_start.isoformat(),'to':(start-timedelta(days=1)).isoformat()},reason_code=None)
            for key in METRICS:
                value,old=presented.get(key,flow[key]),previous_presented.get(key,previous[key])
                metrics[key]=dict(previous=num(old),delta=num(value-old),pct=num((value-old)/old*100) if old>0 else None)
    if charts:
        points, note = _comparable_trend(entries, cn, start, last, stock_first, ccys)
        trend = chart_semantic.trend(charts, points, chart_period, period['to'], note=note, base=base_of(ccys))
    else:
        trend = _trend(entries, cn, start, last, stock_first, ccys) if period['to'] else None
    payload=dict(schema_version=1,currency=base_of(ccys),period=period,source=dict(kind='current_ledger'),stock=stock,
                 flow=dict(income=num(income),expense=num(expense),surplus=num(presented['surplus']),
                           saving=num((income-expense)/income*100) if income>0 else None,
                           daily=num(flow['expense']/days) if days else None,profit=num(flow['profit']),fv=num(flow['fv']),fx=num(flow['fx']),
                           remeasure=num(flow['fv']+flow['fx']),spend_cats=categories('expense'),income_cats=categories('income'),sankey=sankey),
                 comparison=comparison,trend=trend,
                 diagnostics=diagnostics(root,loaded,cn,last if period['to'] else None,stock_first,policy_files=queries.report_files.policy_files))
    if basis:
        payload['flow'].update(actual_cash_views.evidence(flow), saving=None,
            spend_cats=actual_cash_views.categories(flow,-1), income_cats=actual_cash_views.categories(flow,1))
    if include=='1':
        payload['transactions'] = _transactions(root, entries, cn, period, flow, ccys, args,
            cached=partial(queries.derive, root), queries=queries, ident=ident, identities=identities)
    return payload
