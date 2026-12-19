"""Versioned chart values from observed ledger facts, without presentation geometry."""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
import json

from core.presentation_amounts import cash_amount, currency_amount


SCHEMA = 'ledger.chart.semantic.v1'


class ChartSchemaError(ValueError):
    """The query explicitly requested an unsupported or repeated chart schema."""


def requested(args):
    values = args.getlist('chart_schema') if hasattr(args, 'getlist') else (
        [args['chart_schema']] if 'chart_schema' in args else []
    )
    if not values:
        return False
    if values != [SCHEMA]:
        raise ChartSchemaError('图表格式无效或重复，请重新读取。')
    return True


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                             separators=(',', ':')).encode()).hexdigest()


def period_key(first, last):
    if first is None or last is None:
        return None
    return str(first) if first == last else f'{first}..{last}'


@dataclass(frozen=True)
class ChartContext:
    ledger: str
    policy_revision: str
    inputs: str

    def chart(self, kind, period, as_of, data, *, reason=None):
        scope = dict(ledger=self.ledger, period=period, as_of=as_of,
                     archive=None, policy_revision=self.policy_revision)
        availability = dict(state='ready' if data is not None else 'unavailable', reason=reason)
        return dict(schema=SCHEMA, kind=kind, scope=scope,
                    revision=digest([self.inputs, scope, kind, availability, data]),
                    availability=availability, data=data)


def _plain(value):
    if not value:
        return '0'
    return format(value, 'f')


def _reading(identifier, label, value, unit, token, share=None, *, shown=None):
    sign = 'positive' if value > 0 else 'negative' if value < 0 else 'zero'
    if not value:
        value = Decimal(0)
    if unit == '%':
        printed = f'{value:,.2f}'
        if value and Decimal(printed.replace(',', '')) == 0:
            printed = format(value, ',f')
    else:
        # Current monetary series are denominated in CNY. Keep the exact
        # decimal and sign for chart geometry and round only the label.
        printed = currency_amount(value if shown is None else shown, unit, grouped=True)
    display = printed + ('%' if unit == '%' else f' {unit}')
    return dict(id=identifier, label=label, amount=dict(exact=_plain(value), display=display, unit=unit),
                share=_plain(share) if share is not None else None, sign=sign, token=token)


def trend(context, points, period, as_of, *, note=None, label="净资产", reading_labels=None, base="CNY"):
    if not any(value is not None for _, _, value in points):
        return context.chart('trend', period, as_of, None, reason='该期间暂无可用净资产数据。')
    series_id = 'estimated-net-worth' if reading_labels else 'net-worth'
    data = dict(series=[dict(id=series_id, label=label)], points=[
        dict(id=identifier, label=stamp, values=[
            dict(series_id=series_id, reading=_reading(series_id, (reading_labels or {}).get(identifier, label), value, base, 'asset')
                 if value is not None else None)
        ]) for identifier, stamp, value in points
    ])
    return context.chart('trend', period, as_of, data, reason=note)


def currency_positions(balance_sheet, currencies, rates, *, observed_only=False):
    assets, liabilities = balance_sheet.assets_ccy, balance_sheet.liabs_ccy
    return [(currency, (Decimal(assets.get(currency, 0)) - Decimal(liabilities.get(currency, 0))) * rates[currency])
            for currency in currencies
            if not observed_only or currency in assets or currency in liabilities]


def exposure(context, positions, period, as_of, *, base="CNY"):
    if positions is None:
        return context.chart('exposure', period, as_of, None, reason='该截止日暂无可用的币种余额。')
    total = sum((abs(value) for _, value in positions), Decimal(0))
    return context.chart('exposure', period, as_of, dict(items=[
        _reading(currency, currency, value, base,
                 'positive' if value > 0 else 'negative' if value < 0 else 'neutral',
                 abs(value) / total if total else None)
        for currency, value in positions
    ]))


FLOW_CATEGORIES = {
    '工资收入': ('salary', 'income'), '其他收入': ('other-income', 'income'),
    '动用存量资金': ('existing-funds', 'transfer'), '投资净回收': ('investment-withdrawal', 'asset'),
    '新增借款': ('new-debt', 'liability'), '退回支出': ('returned-expense', 'transfer'),
    '生活费用': ('living-expense', 'expense'), '文教娱乐': ('culture-expense', 'expense'),
    '其他支出': ('other-expense', 'expense'), '偿还借款': ('debt-repayment', 'liability'),
    '投资净投入': ('investment-contribution', 'asset'), '结余留存': ('retained-funds', 'positive'),
    '收入退回': ('returned-income', 'transfer'),
}


def flow(context, sources, sinks, period, as_of, center_label, *, cash_categories=False, cash_surplus=None, base="CNY"):
    sources = sorted(((name, value) for name, value in sources if value > 0), key=lambda item: -item[1])
    sinks = sorted(((name, value) for name, value in sinks if value > 0), key=lambda item: -item[1])
    if cash_categories:
        if cash_surplus is None:
            income = sum((v for k, v in sources if k != '动用存量资金'), Decimal(0))
            expense = sum((v for k, v in sinks if k != '结余留存'), Decimal(0))
            cash_surplus = cash_amount(income) - cash_amount(expense)
        if not cash_surplus:
            sources = [(k, v) for k, v in sources if k != '动用存量资金']
            sinks = [(k, v) for k, v in sinks if k != '结余留存']
    if not sources or not sinks:
        return context.chart('flow', period, as_of, None, reason='本期暂无资金流。')
    # When a sub-cent balancing node is omitted, normalize each visible
    # side by its own exact total. Never move the residual into a category.
    left = sum((value for _, value in sources), Decimal(0))
    right = sum((value for _, value in sinks), Decimal(0))
    total = max(left, right) if cash_categories else left
    center = dict(_reading('funds', center_label, total, base, 'equity', Decimal(1)), side='center')
    nodes, links = [center], []
    for side, group in [('left', sources), ('right', sinks)]:
        basis = right if cash_categories and side == 'right' else left
        for label, value in group:
            shown = None
            if cash_categories:
                identifier = f'actual-cash:{side}:{digest(label)}'
                token = 'income' if side == 'left' else 'expense'
                if label in ('动用存量资金', '结余留存'):
                    token = FLOW_CATEGORIES[label][1]
                    shown = abs(cash_surplus)
            else:
                identifier, token = FLOW_CATEGORIES[label]
            reading = _reading(identifier, label, value, base, token, value / basis, shown=shown)
            nodes.append(dict(reading, side=side))
            origin, target = (identifier, center['id']) if side == 'left' else (center['id'], identifier)
            links.append(dict(reading, id=f'flow:{identifier}', **{'from': origin, 'to': target}))
    return context.chart('flow', period, as_of, dict(nodes=nodes, links=links))


def _percentage(value):
    with localcontext() as precision:
        precision.prec = max(precision.prec, len(value.as_tuple().digits) + 2)
        return value * Decimal(100)


def returns(context, months, benchmark, *, portfolio_label="组合收益率"):
    period = period_key(months[0]['month'], months[-1]['month']) if months else None
    as_of = (months[-1]['end'] - timedelta(days=1)).isoformat() if months else None
    benchmarks = {row['month']: row['r'] for row in benchmark['rows']} if benchmark else {}
    points = []
    for row in months:
        month, value = row['month'], row['r']
        baseline = benchmarks.get(month)
        points.append(dict(id=month, label=month,
                           portfolio=_reading('portfolio', portfolio_label, _percentage(value), '%', 'accent')
                           if value is not None else None,
                           benchmark=_reading('benchmark', f"基准（{benchmark['symbol']}）", _percentage(baseline), '%', 'neutral')
                           if baseline is not None else None))
    if not any(point['portfolio'] or point['benchmark'] for point in points):
        return context.chart('returns', period, as_of, None, reason='暂无可计算的月度收益率。')
    return context.chart('returns', period, as_of, dict(points=points, basis='Modified Dietz'))
