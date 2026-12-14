"""Present the source quotes behind each reported exchange rate."""
from datetime import timedelta
from core.domain.accounting_policy import base_of
from core.domain.market_prices import exchange_paths as paths, exchange_rates as rates


def rows(entries, cutoff, currencies, period, label):
    base = base_of(currencies)
    result = []
    for ccy, (rate, evidence) in paths(entries, cutoff, currencies).items():
        valid=rate is not None and rate.is_finite() and rate>0
        legs = []
        for p in evidence:
            source = (p.meta or {}).get('source') or (p.meta or {}).get('price_source')
            legs.append(dict(from_=p.currency, to=p.amount.currency,
                             rate=str(p.amount.number), date=p.date.isoformat(),
                             source=source if isinstance(source, str) else None))
        legs = [{('from' if k == 'from_' else k): v for k, v in leg.items()} for leg in legs]
        result.append(dict(id=f'{period}:{ccy}', currency=ccy, quote_currency=base,
            period=period, period_label=label, as_of=(cutoff - timedelta(days=1)).isoformat(),
            rate=str(rate) if valid else None,
            quote_date=legs[0]['date'] if len(legs) == 1 else None,
            source=legs[0]['source'] if len(legs) == 1 else ('本位币' if ccy == base else None),
            status='ok' if valid else 'missing', legs=legs))
    return result
