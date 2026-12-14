"""Prepare disclosure facts from the archived before and frozen candidate after."""
from datetime import date
from decimal import Decimal

from core import report_model, report_views
from core.contracts.errors import IncompleteReporting, ViewError
from core.contracts.period import month_window
from core.reporting_integrity import ensure
from core.statement_models import bs_model, rates_at


CODE = 'material_prior_error'


def _opening_values(selected, start):
    entries, currencies = selected.entries, selected.currencies
    rates = rates_at(entries, start, ccys=currencies)
    ensure(entries, currencies, start, rates)
    values = bs_model(entries, report_model.cn_map(entries), start, ccys=currencies,
                      eq_tech=selected.equity_technical, accounting_version=selected.version,
                      counterparty_presentation=selected.counterparty_presentation)
    rows = {
        ('opening:assets', '资产合计'): values.assets_cny,
        ('opening:liabilities', '负债合计'): values.liabs_cny,
        ('opening:equity', '所有者权益'): values.equity.total_cny,
        ('opening:fixed_equity', '直接权益'): values.equity.fixed_cny,
        ('opening:retained_result', '累计损益'): values.equity.pnl_cny,
    }
    for side, groups in (('assets', values.assets), ('liabilities', values.liabs)):
        for group in groups:
            for row in group.rows:
                rows[(f'opening:{side}:{row.account}', row.label)] = row.cny
    return {'bs': {key: {'label': label, 'value': amount} for (key, label), amount in rows.items()}}


def record(root, candidate, draft, comparisons, editions, *, queries, statement_diffs):
    first = comparisons[0]
    month = first['month']
    old, new = first['before_archive'], editions[month]
    start = date.fromisoformat(month + '-01')
    opening = dict(month=month, as_of=start.isoformat(), available=False, rows=[])
    try:
        before = report_views.source(root, month, [], queries=queries, archive=old)
        after = report_views.source(candidate, month, [], queries=queries, archive=new)
        if not before.native_proof.coverage_complete or not after.native_proof.coverage_complete:
            opening['reason'] = '最早比较期的冻结账簿缺少可核验的完整输入，期初影响未能可靠量化。'
        else:
            tables = statement_diffs(_opening_values(before, start), _opening_values(after, start), first['unit'])
            opening.update(available=True, rows=_affected(tables[0]['rows']))
    except (IncompleteReporting, ViewError, KeyError):
        opening['reason'] = '最早比较期期初的完整账务或换算依据不足，期初影响未能可靠量化。'
    issued_months = [value for value in queries.month_reads.known_months(root)
                     if queries.month_reads.has_issued(root, value)]
    disclosure_month = month_window(max(issued_months, default=month))[1].isoformat()[:7]
    return {
        'id': draft['id'],
        'reason': draft['reason']['text'],
        'evidence': draft['reason']['evidence'],
        'recorded_at': draft['updated_at'],
        'disclosure_month': disclosure_month,
        'months': [
            dict(month=row['month'], before_archive=row['before_archive'], after_archive=editions[row['month']],
                 statements=[{**table, 'rows': _affected(table['rows'])} for table in row['statements']])
            for row in comparisons
        ],
        'opening': opening,
    }


def _affected(rows):
    return [row for row in rows if row['delta'] is None or Decimal(row['delta']) != 0]
