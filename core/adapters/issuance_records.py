"""Observe formal archive and interim issuance on the selected month root."""
from datetime import date

from core.application.ports.month_read_files import IssuanceStatus
from core.contracts import request_memo
from core.adapters import archive_records, interim_records, month_inventory
from core.adapters.monthly_records import _collect, _physical_root, _validated_read, calendar_period, legacy_issue_evidence


def has_readable_archive(root, month):
    """Any readable issue is enough to keep this month's extraction history."""
    return bool(archive_records.issued_editions(root, month))


def _issued_stamp(manifest):
    value=manifest.get('created_at')
    text=value.isoformat() if hasattr(value,'isoformat') else value if isinstance(value,str) else None
    try:day=date.fromisoformat(text[:10]).isoformat() if text else None
    except ValueError:return None,None
    return text,day

@_validated_read
def formal_archive(root,month,as_of=None):
    ""




    period = calendar_period(month, as_of)
    if period["phase"] != "ended":
        return None
    return _formal_edition(root, month, period, archive_records.issued_editions(root, month))


def _formal_edition(root, month, period, editions):
    if period["phase"] != "ended" or not editions:
        return None
    early = (interim_records.read(root, month) or {}).get("early_archives") or []
    for name, manifest in reversed(editions):
        _, day = _issued_stamp(manifest)
        if name in early or manifest.get("issue_kind") == "early":
            continue
        if day is None or day >= period["earliest_close_on"]:
            return name
    return None


def issuance_status(root, month, as_of=None):
    with request_memo.capture() as observations:
        root = _physical_root(root)
    period = calendar_period(month, as_of)

    def collect():
        reports, linked = legacy_issue_evidence(root, month)
        editions = archive_records.issued_editions(root, month)
        formal = _formal_edition(root, month, period, editions)
        issued = bool(editions) or linked
        closed = period["phase"] == "ended" and (formal is not None if editions else linked)
        early = None
        if editions and formal is None:
            name, manifest = editions[-1]
            early = dict(archive=name, issued_at=_issued_stamp(manifest)[0])
        return IssuanceStatus(reports, issued, closed, formal, early)

    return request_memo.memo("issuance-status", (str(root), month, period["today"]),
                             lambda: _collect("issuance-status", collect, observations), copy=True)


def is_closed(root, month, as_of=None):
    return issuance_status(root, month, as_of).closed

def last_closed_month(root, as_of=None):
    return max((month for month in month_inventory.known_months(root) if is_closed(root, month, as_of)), default=None)
