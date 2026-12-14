"""Bind the month file evidence operations used by workflow and review reads."""
import re
from pathlib import Path

from core import month_files
from core.adapters import month_inventory
from core.adapters import issuance_records, month_posting_records, month_price_records, run_queries, source_overlay
from core.adapters.beancount_read import BeancountReadAdapter
from core.adapters.extract_sections import extracted_sources
from core.adapters.month_block_read import _parse_chunk, read_chunks
from core.adapters.monthly_records import _collect, _physical_root, calendar_period
from core.contracts import request_memo


class FileMonthReads:
    known_months = staticmethod(month_inventory.known_months)
    first_reporting_month = staticmethod(month_inventory.first_reporting_month)
    calendar_period = staticmethod(calendar_period)
    read_files = staticmethod(month_files.read_files)
    issuance_status = staticmethod(issuance_records.issuance_status)
    month_path = staticmethod(month_files._month_file)
    is_closed = staticmethod(issuance_records.is_closed)
    has_issued = staticmethod(month_files.has_issued)
    formal_archive = staticmethod(issuance_records.formal_archive)
    main_digest = staticmethod(month_files.main_digest)
    block_filled = staticmethod(month_files.is_block_filled)
    extract_trailer = staticmethod(month_files.read_extract_trailer)
    apply_changes = staticmethod(month_posting_records.apply_changes)
    posting_issue = staticmethod(month_posting_records.close_posting_issue)
    funding_pending = staticmethod(month_posting_records.funding_pending)
    prices_digest = staticmethod(month_price_records.prices_digest)
    active_run = staticmethod(run_queries.active)

    def extracted_sections(self, path, *, legacy_posting_names=False):
        return extracted_sources(path, legacy_posting_names=legacy_posting_names)

    def uncommitted_ledger(self, root):
        ledger = BeancountReadAdapter().read(root)
        return ledger.entries, ledger.errors

    def newest_report_mtime(self, root, month):
        return month_files._newest_report(Path(root) / "reports" / month)

    def input_mtime(self, root, relative):
        # Read-only staleness lookups arrive from report policy in the use case.
        return month_files._mtime(Path(root) / relative)

    def observed_activity(self, root, month, namespace, read):
        with request_memo.capture() as observations:
            root = _physical_root(root)
        return request_memo.memo(
            namespace,
            (str(root), month),
            lambda: _collect(namespace, lambda: read(root), observations),
        )

    def manual_activity(self, root, month):
        def has_manual_bookings(selected):
            return any(_parse_chunk(chunk) is not None for chunk in read_chunks(selected, month))

        return self.observed_activity(root, month, "month-manual-activity", has_manual_bookings)

    def source_activity_owners(self, root, month):
        return {(row["entry_id"], row["revision"]) for row in source_overlay.active(root)
                if row["effective_values"]["date"][:7] == month}

    def month_in_main(self, root, month):
        path = self.month_path(root, month)
        return bool(path.exists() and path.read_text(encoding="utf-8").strip()
                    and month_files._in_main(Path(root), month))

    def manual_accounts(self, root, month):
        """月文件里写在 auto-import 标记块**之外**的科目集合。"""
        mf = Path(root) / "ledger" / month[:4] / f"{month[5:7]}.bean"
        if not mf.exists():
            return set()
        text = mf.read_text(encoding="utf-8")
        mark_in, mark_out = f";; >>> auto-import {month}", f";; <<< auto-import {month}"
        i, j = text.find(mark_in), text.find(mark_out)
        outside = text if i < 0 else text[:i] + text[j + len(mark_out):] if j > i else text[:i]
        return {m for m in re.findall(r"^\s+([A-Z][\w:>\-]+)", outside, re.M)}
