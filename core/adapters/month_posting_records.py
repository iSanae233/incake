"""Read committed or interrupted apply evidence from the month and review files."""
from pathlib import Path
import re

from core.contracts.operation_paths import queue_path
from core.adapters import investment_evidence
from core.domain import investment_facts
from core.adapters.review_queue_file import load_queue
from core.domain.review_decisions import decisions_digest, format_block_stamp, overrides_digest
from core.month_files import _in_main, _month_file, _mtime, is_block_filled, read_extract_trailer


_STAMP_RE = re.compile(
    r"\[extract:([0-9a-f]{16}|-) decisions:([0-9a-f]{16}) "
    r"overrides:([0-9a-f]{16})(?: investment:([0-9a-f]{16}))?\]")




def read_block_stamp(root, month):
    """月文件自动块开标记上的并账戳 `{extract, decisions, overrides}`；
    没有（纪元前并的账、演示预置的空块）返回 None。"""
    mf = _month_file(Path(root), month)
    try:
        text = mf.read_text(encoding="utf-8")
    except OSError:
        return None
    key = f";; >>> auto-import {month}"
    i = text.find(key)
    if i < 0:
        return None
    line = text[i:text.find("\n", i) if text.find("\n", i) >= 0 else None]
    m = _STAMP_RE.search(line)
    if not m:
        return None
    stamp = {"extract": None if m.group(1) == "-" else m.group(1),
             "decisions": m.group(2), "overrides": m.group(3)}
    if m.group(4):
        stamp["investment"] = m.group(4)
    return stamp


def funding_pending(root, month, *, stamp=None):
    if stamp is None:
        stamp = read_block_stamp(root, month) or {}
    records, _ = investment_evidence.read_reward_records(root, month)
    revision = investment_facts.funding_posting_revision(records, month)
    saved = stamp.get("investment")
    if revision == saved:
        return False
    purchases = investment_facts.purchase_reward_records(records, month)
    if saved is not None or any(record.get(investment_facts.ADOPTED_PURCHASE)
                                for record in purchases):
        return True
    # On upgrade older books lack the suffix. A complete posted reward proof
    # establishes that the same confirmation was already applied.
    return not _legacy_rewards_posted(root, month, purchases)


def _legacy_rewards_posted(root, month, records):
    from core.journal.core.data import Transaction
    from core.journal.parser import parser
    from collections import Counter
    import json

    path = _month_file(Path(root), month)
    if not path.is_file():
        return False
    entries, errors, _ = parser.parse_file(str(path))
    if errors:
        return False
    proofs = Counter()
    for entry in entries:
        if not isinstance(entry, Transaction) or (entry.meta or {}).get("investment_contribution") != investment_facts.REWARD:
            continue
        try:
            investment_facts.external_reward_amount(entry)
            proofs[investment_facts.digest(json.loads(entry.meta["investment_reward_proof"]))] += 1
        except (KeyError, TypeError, ValueError):
            return False
    return all(proofs[investment_facts.digest(record)] == 1 for record in records)


def apply_changes(root, month, data=None):
    """月文件自动块 vs 它上次并账时消费的东西（只在块已有内容时有意义）。

    返回 `{basis, extract_changed, decisions_changed, overrides_changed}`：
      basis = "stamp"  块上有并账戳：识别结果摘要、确认摘要、改判摘要逐项
                       比内容（主路径）
              "mtime"  纪元前并的账没有戳：退回既有口径——提取产物 / 队列
                       比月文件新（与旧 `stale_queue` 同一条），分不出确认
                       还是改判时一律记在 decisions_changed
    """
    root = Path(root)
    mf = _month_file(root, month)
    qp = queue_path(root, month)
    ex = root / "ledger" / f"extracted-{month}.bean"
    data = load_queue(root, month) if data is None else data
    if apply_incomplete(root, month):
        return {"basis": "incomplete", "extract_changed": True,
                "decisions_changed": bool(qp.exists() and _mtime(qp) > _mtime(mf)),
                "overrides_changed": False}
    st = read_block_stamp(root, month)
    if st is not None:
        tr = read_extract_trailer(ex) if ex.exists() else None
        if tr is not None and tr.get("extract") and st["extract"]:
            ext_changed = tr["extract"] != st["extract"]
        else:
            # 一边没有识别结果摘要（纪元前的提取产物）：退回 mtime 这一项
            ext_changed = ex.exists() and _mtime(ex) > _mtime(mf)
        return {"basis": "stamp", "extract_changed": bool(ext_changed),
                "decisions_changed": decisions_digest(data) != st["decisions"],
                "overrides_changed": overrides_digest(data) != st["overrides"]}
    return {"basis": "mtime",
            "extract_changed": bool(ex.exists() and _mtime(ex) > _mtime(mf)),
            "decisions_changed": bool(qp.exists() and _mtime(qp) > _mtime(mf)),
            "overrides_changed": False}


def apply_pending_path(root, month):
    return Path(root) / "ledger" / f".apply-pending-{month}"


def apply_incomplete(root, month):
    if apply_pending_path(root, month).exists():
        return True
    # Older failed two-pass writes have no pending marker. A modern extraction
    # paired with an unstamped filled block was never successfully committed.
    return (is_block_filled(root, month)
            and read_block_stamp(root, month) is None
            and read_extract_trailer(Path(root) / "ledger" / f"extracted-{month}.bean") is not None)


def queue_changed_since_apply(root, month, data=None):
    """队列（确认或改判）在上次并账之后有没有改动——旧 `flags.stale_queue`
    与 `core/queue_api.overrides_pending` 共用的**唯一**口径（坑 116 同族）。
    块里还没内容（从未并过账）时为 False。"""
    if not is_block_filled(root, month):
        return False
    ch = apply_changes(root, month, data)
    return bool(ch["decisions_changed"] or ch["overrides_changed"])


def close_posting_issue(root, month, *, changes=None):
    """The close writer and workflow share the same read-only posting checks."""
    root = Path(root)
    if apply_incomplete(root, month):
        return dict(code="apply_incomplete", detail="上次入账未完成，请先重新入账；已保存的确认仍然保留。")
    stamp = read_block_stamp(root, month)
    if funding_pending(root, month, stamp=stamp or {}):
        return dict(code="investment_funding_posting_required", detail="购股资金确认已保存，请更新购股入账。")
    extracted = (root / "ledger" / f"extracted-{month}.bean").is_file()
    if extracted and not (is_block_filled(root, month) and _in_main(root, month)):
        return dict(code="posting_required", detail="这个月的账单识别了但从未入账，请先确认并入账。")
    if stamp is not None or extracted:
        changes = apply_changes(root, month) if changes is None else changes
        if any(changes[k] for k in ("extract_changed", "decisions_changed", "overrides_changed")):
            return dict(code="posting_outdated", detail="账单或确认已有变动，请先重新入账，再出本月报表。")
    return None

