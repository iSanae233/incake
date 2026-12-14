"""Independent, cached market-estimate reads for Overview."""
from core.domain.accounting_policy import base_of
from datetime import date, timedelta
from decimal import Decimal

from core.journal.core.data import Transaction

from core import chart_semantic, report_model
from core.application import chart_source
from core.contracts.errors import ViewError
from core.contracts.period import month_last_day
from core.domain import net_worth_trend


MAX_REFRESH_DAYS = 370
REFERENCE_MARGIN = 6


def parse_range(first, last, today):
    try:
        start, end = date.fromisoformat(first), date.fromisoformat(last)
        if start.isoformat() != first or end.isoformat() != last or start > end or end > today:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ViewError('请选择有效的估值趋势日期。', 'date_from') from exc
    return start, end


def _inputs(root, start, end, queries):
    loaded = queries.load(root)
    entries = loaded.entries
    files = queries.report_files
    pol = files.policy_files.projection(root)
    configured = files.policy_files.currencies(root)
    pairs = net_worth_trend.needed_pairs(entries, pol, start, end, configured)
    return loaded, pol, configured, pairs


def _canonical_days(root, selected, queries):
    formal = {}
    for day in selected:
        month = day.strftime('%Y-%m')
        if day != month_last_day(month):
            continue
        archive = queries.month_reads.formal_archive(root, month)
        if not archive:
            continue
        document = queries.report_files.archive_payload(root, month, archive)
        if not document:
            continue
        source = document.get('statements') or {}
        if source.get('cutoff') != (day + timedelta(days=1)).isoformat():
            continue
        # The statement's equity total preserves the balance-sheet net before
        # assets and liabilities are independently rounded for presentation.
        equity = source['bs'].get('eq_total')
        if equity is not None:
            formal[day] = Decimal(str(equity))
    return formal


def build(root, start, end, today, *, queries, market):
    from core.daily_summary import reliable_boundaries

    loaded, policy, currencies, pairs = _inputs(root, start, end, queries)
    entries = loaded.entries
    ledger = queries.scopes.root_key(root)
    first_txn = min((entry.date for entry in entries if isinstance(entry, Transaction) and entry.date <= today),
                    default=None)
    first, _ = reliable_boundaries(root, first_txn, policy_files=queries.report_files.policy_files)
    selected = net_worth_trend.dates(start, end, first)
    formal = _canonical_days(root, selected, queries)
    earliest = max(start - timedelta(days=REFERENCE_MARGIN), date.min + timedelta(days=7)) if start > date.min + timedelta(days=7) else start
    cache = market.read(ledger)
    needed = bool(selected and (end - start).days < MAX_REFRESH_DAYS
                  and market.pending(cache, pairs, earliest, end, today))
    observations = market.observations(cache, pairs)
    rows = net_worth_trend.estimate(entries, policy, selected, currencies, observations, formal)
    has_market = any(kind in ('market', 'mixed') for _, _, kind, _, _ in rows)
    has_other = any(kind in ('book', 'mixed') for _, _, kind, _, _ in rows)
    context = chart_source.observe(root, (loaded._proof,), queries=queries)
    points = [(day.isoformat(), day.isoformat(), value) for day, value, _, _, _ in rows]
    basis = {}
    names = report_model.cn_map(entries)
    for day, _, status, carried, evidence in rows:
        iso = day.isoformat()
        caption = {
            'market': '每日估值', 'mixed': '估值及账面', 'book': '账面', 'issued': '正式月末', 'unavailable': '暂无可靠依据',
        }[status]
        if carried:
            labels = [names.get(account, ('', ''))[1] or account for account in carried]
            caption += '（沿用账面 ' + '、'.join(dict.fromkeys(labels)) + '）'
        if evidence and evidence != day:
            caption += '（最早报价 ' + evidence.isoformat() + '）'
        basis[iso] = caption
    note = ('部分项目沿用账面，月末正式值按发行版承接。' if has_other and formal else
            '价格或净值不足的项目沿用账面。' if has_other else
            '正式月末使用当月发行版。' if formal else None)
    chart = chart_semantic.trend(context, points, chart_semantic.period_key(start, end), end.isoformat(),
                                 label='每日估值', reading_labels=basis, note=note, base=base_of(currencies))
    return dict(ledger=ledger, refresh_needed=needed, has_market=has_market, chart=chart)


def refresh(root, start, end, today, expected, *, queries, market, fetch):
    ledger = queries.scopes.root_key(root)
    if ledger != expected:
        raise ViewError('账本已切换，请重新读取估值日期。', 'ledger', 409, code='source_changed')
    if (end - start).days >= MAX_REFRESH_DAYS:
        return dict(refreshed=False)
    _, _, _, pairs = _inputs(root, start, end, queries)
    earliest = start - timedelta(days=REFERENCE_MARGIN) if start > date.min + timedelta(days=REFERENCE_MARGIN) else start
    return dict(refreshed=market.refresh(ledger, pairs, earliest, end, today, fetch))
