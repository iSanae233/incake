"""Effective refund references on current and issued input sides."""
from pathlib import Path

from core.application.saved_review import recorded_items
from core.contracts import archive_paths
from core.contracts.errors import RefundLinkError
from core.domain.refund_reference import _posted_ref


_FIELD = 'refund.original'
STALE = 'refund_source_stale'


def saved_original_references(root,*,files):
    """Effective saved references across all months, including issued inputs.

    No candidate inference or reference rewriting. A live cleared decision
    supersedes its applied copy; issued references remain read from archives.
    The caller decides what to preserve after independently verifying facts.
    """
    root = Path(root)
    references = []
    for month in files.known_months(root):
        sources = [root]
        if files.closed(root,month):
            archive = files.latest_archive(root, month)
            if archive is None:
                raise RefundLinkError('已结月份缺少定稿归档，无法核验已保存退款引用', _FIELD, STALE)
            # Preserve issued links as well as newly saved amendments awaiting
            # a re-close; clearing live data must not erase issued evidence.
            sources.insert(0, archive_paths.inputs_root(root, month, archive))
        for source in sources:
            records = {tid: _posted_ref(txn) for tid,txn in files.posted(source,month).items()
                       if _posted_ref(txn) is not None}
            for item in recorded_items(source, month):
                tid = item.get('id')
                if not tid:
                    continue
                refund = (item.get('decision') or {}).get('refund') or {}
                if isinstance(refund,dict) and 'original' in refund:
                    records[tid] = refund['original']
                elif 'decision' in item:
                    records.pop(tid, None)
            references.extend(ref for ref in records.values()
                              if isinstance(ref,dict) and all(isinstance(ref.get(k),str) and ref[k]
                                  for k in ('month','entry_id','basis_revision')))
    return references
