"""Host-side validation of untrusted CSV service replies. Never open the original."""
from datetime import date
from decimal import Decimal
import re


def require(value):
    if not value:
        raise ValueError("invalid_response")


def shape(obj, keys):
    require(type(obj) is dict and obj.keys() == set(keys.split()))


def string(value, limit):
    require(type(value) is str and len(value) <= limit and '\0' not in value)
    value.encode("utf-8")


def definition(obj):
    flags = "identity_required currency_required secondary_identity positional unverified_scope"
    shape(obj, "id revision product date_protocol " + flags)
    string(obj["id"], 64)
    require(re.fullmatch("[a-z][a-z0-9-]{0,63}", obj["id"]))
    require(type(obj["revision"]) is int and 0 < obj["revision"] < 2**31)
    require(obj["product"] in ("deposit", "credit_card"))
    require(type(obj["date_protocol"]) is int and obj["date_protocol"] in (1, 2))
    require(all(type(obj[k]) is bool for k in flags.split()))
    require(not obj["secondary_identity"] or (obj["identity_required"] and obj["positional"]))
    return obj


def day(value):
    string(value, 10)
    require(date.fromisoformat(value).isoformat() == value)


def amount(value, manual=False):
    string(value, 38)
    pattern = (r"-?(0|[1-9][0-9]{0,14})(\.[0-9]{1,8})?" if manual else
               r"-?(0|[1-9][0-9]{0,23})(\.[0-9]{1,12})?")
    require(re.fullmatch(pattern, value))
    require(not manual or Decimal(value) != 0)


def validate(obj, currency, *, manual=False, identity_required=False):
    shape(obj, "schema_version source_ref identity_evidence currency coverage transactions record_count")
    require(obj["schema_version"] == "1.0-draft.1" and obj["source_ref"] == "source-1")
    unit = obj["currency"]
    string(unit, 3)
    require(re.fullmatch("[A-Z]{3}", unit) and (currency is None or currency == unit))
    identity = obj["identity_evidence"]
    if identity_required:
        string(identity, 256)
        require(identity and identity.strip() == identity and identity.isprintable())
    else:
        require(identity is None)
    coverage = obj["coverage"]
    shape(coverage, "declared observed")
    periods, entries = coverage["declared"], obj["transactions"]
    count = obj["record_count"]
    require(type(periods) is list and len(periods) <= (0 if manual else 512))
    require(type(entries) is list and type(count) is int and
            0 < count == len(entries) + len(periods) <= 50000)
    numbers = set()
    for group in (periods, entries):
        previous = 0
        for item in group:
            require(type(item) is dict)
            n = item.get("row")
            require(type(n) is int and previous < n <= 50065 and n not in numbers)
            numbers.add(n)
            previous = n
    require(max(numbers) - min(numbers) + 1 == count and min(numbers) <= 66)
    require(not manual or min(numbers) == 2)
    for p in periods:
        shape(p, "row start end opening closing")
        day(p["start"])
        day(p["end"])
        require(p["start"] <= p["end"])
        for k in ("opening", "closing"):
            if p[k] is not None:
                amount(p[k])
    days = []
    for row in entries:
        shape(row, "row booking_date description account_delta native_id")
        day(row["booking_date"])
        days.append(row["booking_date"])
        amount(row["account_delta"], manual)
        string(row["description"], 4096)
        if manual:
            require(row["description"].strip() and row["native_id"] is None)
        if row["native_id"] is not None:
            string(row["native_id"], 256)
            require(row["native_id"])
    require(coverage["observed"] == (dict(start=min(days), end=max(days)) if days else None))
    if periods:
        # Repeat the exact-decimal reconciliation on validated fields in the host.
        from incake_connectors.check import reconcile
        reconcile(periods, entries)
    return obj
