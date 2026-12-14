"""Observe posted entry ranges, manual chunks and draft identity reservations."""
from pathlib import Path

from core.adapters import source_overlay
from core.adapters.month_inventory import known_months
from core.adapters import month_block_read
from core.adapters.json_files import read_json
from core.adapters.legacy_read_identity import voucher_selection


class FileEntryFacts:
    known_months = staticmethod(known_months)
    voucher_selection = staticmethod(voucher_selection)
    manual_index = staticmethod(month_block_read.manual_index)
    source_overlay = staticmethod(source_overlay.load)
    read_chunks = staticmethod(month_block_read.read_chunks)
    read_adjustments = staticmethod(month_block_read.read_adjustments)
    auto_block_span = staticmethod(month_block_read.auto_block_span)
    posted_block_month = staticmethod(month_block_read.posted_block_month)

    def planned_manual_ids(self, root):
        reserved = set()
        for path in (Path(root)/'corrections/drafts').glob('cor-*.json'):
            document = read_json(path,{})
            reserved.update(op['_manual_id'] for op in document.get('operations',[]) if op.get('_manual_id'))
        return reserved
