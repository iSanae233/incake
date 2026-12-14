""







from decimal import Decimal


def num(v, nd=2):
    ""






    r = float(round(v, nd)) if isinstance(v, Decimal) else round(float(v), nd)
    return 0.0 if r == 0 else r
