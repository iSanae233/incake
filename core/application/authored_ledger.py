"""Observe explicitly authored monthly accounting facts for source checks."""

def authored_in_month(root, month, *, read_authored):
    """Keep the period's facts outside the automatic import posting block."""
    return read_authored(root, month)
