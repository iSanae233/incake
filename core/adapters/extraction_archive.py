"""Retain exact, versioned copies of source extraction evidence."""
import os
import re
from datetime import datetime
from pathlib import Path

from core import facts
from core.adapters.issuance_records import issuance_status
from core.adapters.month_console import say, debug
from core.contracts.importer_versions import IMPORTER_VERSIONS
from core.domain.source_diagnostics import enrichment_summary


def importer_versions():
    """读取留档头的版本声明。读取失败时保留提取和警告。"""
    try:
        from core.contracts import importer_versions as version_metadata
        return version_metadata.snapshot()
    except Exception as exc:                      # noqa: BLE001 见文档串
        say("！解析器版本清单读取失败，本次提取留档缺这一节")
        debug(f"解析器版本清单读取失败：{exc}")
        return {}


def extract_archive_dir(root, month):
    return root / "archives" / "extracts" / month


def archive_extract(root, month, extracted, versions=None, seq=None, window=None,
                    enrich=None):
    """把本次 extract 的产物留一份档：
    `<数据根>/archives/extracts/<月>/<seq>-extracted.bean`。

    **为什么要留**：`ledger/extracted-<月>.bean` 是每次提取原地覆盖的中间
    产物（还在 .gitignore 里），可它恰恰是「账单原文 → 分录」这一步的唯一
    证据。重跑一次提取，上一次的解析结果就永远消失了——而「上个月这笔
    为什么是那个科目」正是事后最常问、今天完全答不了的问题。留档 + 文件头
    里的 record_seq 与解析器版本清单，把那一问变得可答。

    **留档失败不阻断提取**：它是证据，不是闸。磁盘满、目录权限、
    版本声明缺失……任何一种都只打一行警告。反过来说，
    提取本身失败时根本走不到这里，不存在「给失败的提取留了档」。

    archives/ 整个目录已在 .gitignore 里（结账归档同一条），属账本数据。
    """
    try:
        raw = Path(extracted).read_bytes()
        seq = facts.next_seq(root) if seq is None else seq
        vers = importer_versions() if versions is None else dict(versions)
        dst = extract_archive_dir(root, month) / f"{seq}-extracted.bean"
        dst.parent.mkdir(parents=True, exist_ok=True)
        head = [
            ";; ═══ extract 留档（close_month.archive_extract 生成，只追加，勿改）═══",
            f";; record_seq:  {seq}",
            f";; month:       {month}",
            f";; archived_at: {datetime.now().isoformat(timespec='seconds')}",
            f";; source:      {Path(extracted).name}",
            ";; importer_versions:",
        ]
        head += [f";;   {k}: {v}" for k, v in sorted(vers.items())] or \
            [";;   （清单不可用）"]
        if window:


            head.append(f";; month_window: v{IMPORTER_VERSIONS['month_window']}")
            head += [f";;   {w['name']}: {w['notice']}" for w in window]
        if enrich:


            head.append(f";; enrich: v{enrich.get('version')}")
            head.append(f";;   {enrichment_summary(enrich)}")
        head += [
            ";; ─── 以下为提取产物原样副本（逐字节）───",
            "",
        ]
        blob = ("\n".join(head) + "\n").encode("utf-8") + raw
        tmp = dst.with_name(dst.name + ".part")
        tmp.write_bytes(blob)
        os.replace(tmp, dst)
        debug(f"·· extract 留档 → {dst.relative_to(root).as_posix()}"
              f"（record_seq {seq}）")
        try:
            pruned = prune_extract_archives(root, month, keep=dst)
        except Exception as exc:                  # noqa: BLE001 留档不是闸
            pruned = []
            debug(f"旧识别留档清理失败：{exc}")
        if pruned:
            debug(f"·· 未结账月只留最新一份识别留档，清掉旧的 {len(pruned)} 份")
        return dst
    except Exception as exc:                      # noqa: BLE001 见文档串
        say("！本次提取结果留档失败（不影响提取）")
        debug(f"extract 留档失败：{exc}")
        return None


def month_is_versioned(root, month):
    ""






    status = issuance_status(root, month)
    return status.closed or status.formal is not None or status.early is not None


def prune_extract_archives(root, month, keep):
    """未结账月：识别留档只留最新一份（`keep`），其余删掉；已结账/结过账
    的月份一份不动（F-79）。返回删掉的文件名。

    留档原本「只追加」是为了回答「上个月这笔为什么是那个科目」——那一问
    问的是**结过账的**月份；结账之前的每次重跑都是覆盖重算，旧的识别结果
    没有任何东西引用它（结账归档 vN 的 inputs 是自己的一份拷贝，另算）。
    删不掉只打调试行：留档不是闸。
    """
    if month_is_versioned(root, month):
        return []
    out = []
    d = extract_archive_dir(root, month)
    for f in sorted(d.iterdir()) if d.is_dir() else []:
        if f == keep or not f.is_file():
            continue
        if not re.fullmatch(r"[0-9]+-extracted\.bean(\.part)?", f.name):
            continue
        try:
            f.unlink()
            out.append(f.name)
        except OSError as exc:
            debug(f"旧识别留档删不掉（{f.name}）：{exc}")
    return out
