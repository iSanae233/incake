""
import hashlib
from pathlib import Path

from core.journal.core import data, display_context
from core.journal.parser import printer

from core.domain.voucher_transaction import journal_sort_key


def _ordered_meta(meta):
    return {k: meta[k] for k in sorted(meta or {})
            if k not in {"filename", "lineno"} and not k.startswith("__")}


def content_digest(entries, root, cutoff, version, reporting_basis):
    """Compute the v2 digest using the effective entries and period-specific basis."""
    render = printer.EntryPrinter(dcontext=display_context.DisplayContext())
    digest = hashlib.sha256()
    if version >= 2:
        digest.update(b'accounting-engine:v2:fixed-month-pnl\0')
    digest.update(reporting_basis)
    streams = {}
    for entry in entries:
        if entry.date < cutoff:
            streams.setdefault(type(entry).__name__, []).append(entry)
    for kind in sorted(streams):
        stream = streams[kind]
        if kind == "Transaction":
            stream.sort(key=journal_sort_key)
        digest.update(kind.encode("utf-8") + b"\0")
        digest.update(len(stream).to_bytes(8, "big"))
        for entry in stream:
            # Cached entries belong to every reader: normalize copies only.
            normalized = entry._replace(meta=_ordered_meta(entry.meta))
            if isinstance(entry, data.Transaction):
                normalized = normalized._replace(postings=[
                    p._replace(meta=_ordered_meta(p.meta)) for p in entry.postings])
            elif isinstance(entry, data.Document):
                # The loader makes document paths absolute; moving the same
                # workspace/archive must not change the referenced document.
                try:
                    relative = Path(entry.filename).relative_to(root).as_posix()
                except ValueError:
                    pass
                else:
                    normalized = normalized._replace(filename=relative)
            encoded = render(normalized).encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
    return "v2:" + digest.hexdigest()
