"""Recognition and correction queries over owned source upload observations."""

from datetime import date
import re

from core.adapters import source_archive_inventory
from core.adapters.source_diagnostic_records import read_native_conflicts
from core.contracts.period import correction_month
from core.contracts.source_evidence import error


def uploaded_source_snapshot(root, month, *, observe=False, source_reads):
    """Fingerprint current visible uploads, preserving the source receipt format."""
    return source_reads.upload_digests(root, month, observe=observe)


def declared_csv_coverage(root, month, name, *, source_reads):
    ""
    prefix = source_reads.csv_header(root, month, name)
    if prefix is None:
        return None
    for encoding in ("utf-8-sig", "gbk", "utf-16"):
        try:
            header = prefix.decode(encoding)
        except UnicodeError:
            continue
        start = re.search(r"起始时间[：:]\s*[\[【]?([0-9]{4}-[0-9]{2}-[0-9]{2})", header)
        end = re.search(r"终止时间[：:]\s*[\[【]?([0-9]{4}-[0-9]{2}-[0-9]{2})", header)
        if start and end:
            try:
                left = date.fromisoformat(start.group(1))
                right = date.fromisoformat(end.group(1))
            except ValueError:
                continue
            if left <= right:
                return left.isoformat(), right.isoformat()
    return None

def active_identity_conflicts(root, month, *, source_reads):
    """Expose only the conflict record that still matches the current uploads."""
    same_workspace, diagnostic = read_native_conflicts(root, correction_month(month))
    if not same_workspace:
        raise error("来源核对诊断文件不属于当前账本的指定位置。")
    if not diagnostic:
        return []
    recorded = {key: value for key, value in (diagnostic.get("source_snapshot") or {}).items()
                if not key.startswith("@") and "/" not in key and "\\" not in key}
    if recorded != uploaded_source_snapshot(root, month, observe=True, source_reads=source_reads):
        return []
    return diagnostic.get("identity_conflicts") or []



def last_extract_seq(root, month):
    """Find this source's latest retained recognition receipt."""
    return source_archive_inventory.last_extract_seq(root, correction_month(month))


def upload_sequences(root, month):
    ""
    same_workspace, sequences = source_archive_inventory.upload_sequences(root, correction_month(month))
    if not same_workspace:
        raise error("来源资料目录不属于当前账本的指定位置。")
    return sequences
