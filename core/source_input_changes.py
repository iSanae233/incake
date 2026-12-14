""
from pathlib import Path

from core.adapters.extract_sections import extracted_sources, read_extract_trailer
from core.application.source_observations import last_extract_seq, upload_sequences as _manifest_seqs
from core.contracts.source_formats import CREDENTIAL_EXT, WISE_UNVERIFIED_PREFIX
from core.source_input_snapshot import _observed_input_snapshot, investment_dependency_current
from core.source_status import input_dependency_context


def adopted_inputs_changed(changes, rows):
    """Use current source membership to qualify the unfiltered file differences."""
    unadopted_files = {file for row in rows if not row.get("last_success") for file in row["files"]}
    return bool(
        set(changes["added"]) - unadopted_files
        or changes["removed"] or set(changes["replaced"]) - unadopted_files
        or changes.get("dependencies_changed") or changes.get("version_changes")
        or any(row.get("_legacy_changed") or (
            row.get("last_success") and not row.get("_legacy_files") and row["status"] == "stale"
        ) for row in rows)
    )


def input_changes(root, month, extracted=None, *, is_closed, source_reads, source_context=None):
    """当前账单资料 vs 该月提取产物**上次消费的**输入——内容判据，禁纯 mtime。

    返回 `{basis, added, removed, replaced}`（三个文件名列表，升序）：
      basis = "snapshot"  提取产物带输入快照：逐份比 sha256（主路径）
              "sequence"  纪元前的产物没有快照：退回**事实序号时钟**——上传
                          清单里 seq 大于最近一次识别留档 seq 的文件是识别
                          之后才传/替换的；提取产物分节头里有、盘上已经没有
                          的文件是被删的。序号单调发放（`core/facts`），
                          同内容重传不发号，不会误报
              "none"      两样证据都没有：不知道就是不知道，三个列表为空
              "absent"    还没提取过（没有提取产物）
    `extracted` 缺省为 `ledger/extracted-<月>.bean`。
    """
    root = Path(root)
    p = Path(extracted) if extracted else root / "ledger" / f"extracted-{month}.bean"
    out = {"basis": "absent", "added": [], "removed": [], "replaced": []}
    if not p.exists():
        return out
    from core.application import extraction_versions as extract_versions
    capability = extract_versions.check(root, month, p, is_closed=is_closed)
    if capability["flag"]:
        out["version_changes"] = capability
    is_live_aggregate = p == root / "ledger" / f"extracted-{month}.bean"
    if source_context is None:
        source_context = input_dependency_context(root, month, compare_dependencies=is_live_aggregate, reads=source_reads)
    if source_context[0] is not None and is_live_aggregate:
        out["basis"] = "snapshot"
        out["dependencies_changed"] = source_context[1]
        out["scoped_dependencies_changed"] = out["dependencies_changed"]
        return out
    now = _observed_input_snapshot(root, month, source_reads=source_reads)
    if WISE_UNVERIFIED_PREFIX + month in now:
        # Pre-trailer results cannot prove what was consumed, but a known
        # invalid input in this period is still actionable on the read side.
        out.update(dependencies_changed=True, funding_dependencies_changed=True)
    tr = read_extract_trailer(p)
    if tr is not None:
        old = tr["inputs"]
        reward_key = "@investment_sources/" + month
        if (is_live_aggregate and now.get(reward_key) != old.get(reward_key)
                and investment_dependency_current(root, month, old.get(reward_key), source_reads=source_reads)):
            now.pop(reward_key, None)
            if reward_key in old:
                now[reward_key] = old[reward_key]
        # Modern capability evidence owns version checks. Old aggregate hashes
        # included unrelated parsers; issued history must not drift on upgrade.
        if extract_versions.read_manifest(p) is not None or is_closed(root, month):
            version_keys = {"@alipayhk/versions", "@wechat_bill/versions"}
            old = {k:v for k,v in old.items() if k not in version_keys}
            now = {k:v for k,v in now.items() if k not in version_keys}
        out.update(basis="snapshot",
                   added=sorted(set(now) - set(old)),
                   removed=sorted(set(old) - set(now)),
                   replaced=sorted(n for n in set(now) & set(old)
                                   if now[n] != old[n]))
        dependencies = [n for key in ("added", "removed", "replaced")
                        for n in out[key] if n.startswith(("@alipayhk/","@wechat_bill/","@wise_funding/","@investment_sources/"))]
        if dependencies:
            out["dependencies_changed"] = True
            out["wallet_dependencies_changed"] = any(n.startswith("@wechat_bill/") for n in dependencies)
            out["alipayhk_dependencies_changed"] = any(n.startswith("@alipayhk/") for n in dependencies)
            out["funding_dependencies_changed"] = any(n.startswith("@wise_funding/") for n in dependencies)
            out['investment_dependencies_changed'] = any(n.startswith('@investment_sources/') for n in dependencies)
            for key in ("added", "removed", "replaced"):
                out[key] = [n for n in out[key] if not n.startswith(("@alipayhk/","@wechat_bill/","@wise_funding/","@investment_sources/"))]
        return out
    seq = last_extract_seq(root, month)
    if seq is None:
        out["basis"] = "none"
        return out
    try:
        seen = {n for _l, n in extracted_sources(p)
                if Path(n).suffix.lower() not in CREDENTIAL_EXT}
    except OSError:
        seen = set()
    seqs = _manifest_seqs(root, month)
    newer = {n for n in now if (seqs.get(n) or 0) > seq}
    out.update(basis="sequence",
               added=sorted(n for n in newer if n not in seen),
               removed=sorted(seen - set(now)),
               replaced=sorted(n for n in newer if n in seen))
    return out
