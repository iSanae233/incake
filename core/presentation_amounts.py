"""Format displayed currency amounts without altering source decimals."""
from decimal import Decimal, ROUND_HALF_UP, localcontext



_CRYPTO_UNITS = frozenset({'BTC', 'XBT', 'XXBT', 'ETH', 'XETH', 'ETH2', 'BABY', 'USDT', 'USDC'})


def is_crypto_unit(unit: str) -> bool:
    return unit in _CRYPTO_UNITS


def cash_amount(value: Decimal) -> Decimal:
    ""
    return value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def currency_amount(value: Decimal, unit: str, *, grouped=False) -> str:
    if is_crypto_unit(unit):
        return format(value.copy_abs() if not value else value, ',f' if grouped else 'f')
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        if grouped or value.as_tuple().exponent < -2:
            shown = format(value, ',.2f' if grouped else '.2f')
        else:
            shown = format(value, 'f')
    if shown.startswith('-') and not Decimal(shown.replace(',', '')):
        return shown[1:]
    return shown
