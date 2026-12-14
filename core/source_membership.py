""

_MEMBERS = "__ledger_source_members"


def members(entry):
    return tuple((entry.meta or {}).get(_MEMBERS, ()))


def attach(entry, records):
    """Attach staged, already verified record IDs without changing wire metadata."""
    records = tuple(sorted(set(records)))
    if not records:
        raise ValueError("source membership is empty")
    return entry._replace(meta={**(entry.meta or {}), _MEMBERS: records})


def join(primary, others):
    records = set(members(primary))
    for entry in others:
        records.update(members(entry))
    return attach(primary, records) if records else primary


def without_members(entry):
    """The ordinary Beancount transaction as rendered without transient membership."""
    return entry._replace(meta={k: v for k, v in (entry.meta or {}).items() if k != _MEMBERS})
