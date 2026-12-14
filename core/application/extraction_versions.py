"""Extraction capability evidence shared by status, API and CLI write gates.

Reading versions does not load providers or workspace configuration. Old issued
months stay frozen until an explicit write; legacy evidence is trusted only
when its archived body is byte-for-byte the current extraction.
"""
from pathlib import Path
import json
import os
import re

VERSION = 1
REPORT_ENV = "LEDGER_EXTRACT_VERSION_REPORT"
PREFIX = ";; extract-capabilities: v1 "
WHY_CHANGED = "识别程序已更新"
WHY_MISSING = "识别版本依据不完整"
MESSAGE = "识别结果使用的程序版本已变化或无法核验，请先重新识别本月账单；已保存的人工确认会按原始事实核对保留。"


class OutdatedExtraction(ValueError):
    pass


def current_versions():
    from core.contracts import importer_versions

    versions = importer_versions.snapshot()
    versions["pipeline"] = VERSION
    return versions


def catalogue_versions(versions, rows):
    """Adding an unused CSV format must not invalidate an existing selection."""
    used = {row["channel_id"] for row in rows if row["files"]}
    return {key: value for key, value in versions.items() if not key.startswith("csv_") or key in used}


def _unavailable(versions, cid):
    # A zero dynamic version means the bundled definition failed verification.
    return cid not in versions or (cid.startswith("csv_") and not versions[cid])


def _channel(name):
    from core.application import channel_catalogue as channels
    name = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    api = {"ibkr.yaml": "ibkr", "transferwise.yaml": "wise", "kraken.yaml": "kraken"}
    row, _slot = channels.owner_of(name)
    return api.get(name) or (row or {}).get("id")


def required(sources, inputs):
    ""
    from core.contracts.source_formats import WINDOWED
    from core.contracts.source_formats import wallet_filename
    ids = set(sources.values()) - {None}
    for name in inputs:
        if str(name).startswith(("@wechat_bill/imports/", "@alipayhk/imports/")):
            cid = _channel(name)
            if cid:
                ids.add(cid)
    if not ids:
        return set()
    used = ids | {"pipeline"}
    if ids.intersection({'alipay_cn','wechat'}):used.add('native_events')
    if any(wallet_filename(str(name).replace('\\','/').rsplit('/',1)[-1]) for name in (*sources,*inputs)):
        used.add('wallet_instances')
    if 'ibkr' in ids:
        used.add('dividend_tax')
    if 'wise' in ids:
        used.add('wise_funding')
    if 'za_invest' in ids:
        used.add('investment_sources')
    if any(str(key).startswith('@wise_funding/csv/') for key in inputs):
        used.add('wise_funding_csv')
    if ids.intersection(WINDOWED | {"ibkr"}):
        used.add("month_window")
    from core.wallet_funding import source_dependencies
    uses_hk, uses_wallets = source_dependencies(ids)
    if uses_hk:
        used.add("alipayhk_reconcile")
    if uses_wallets:
        used.update(("enrich", "wallet_history"))
    return used


def manifest(sources, inputs, versions=None):
    versions = current_versions() if versions is None else {**versions, "pipeline": VERSION}
    sources = dict(sorted(sources.items()))
    used = required(sources, inputs)
    if any(_unavailable(versions, cid) for cid in used) or any(not cid for cid in sources.values()):
        raise ValueError("本次识别缺少解析能力版本依据，请重新识别")
    return {"sources": sources, "versions": {cid: versions[cid] for cid in sorted(used)}}


def format_manifest(value):
    return PREFIX + json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


def read_manifest(path):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if line.startswith(PREFIX):
            try:
                value = json.loads(line[len(PREFIX):])
                if (isinstance(value.get("sources"), dict) and isinstance(value.get("versions"), dict)
                        and all(isinstance(k, str) and isinstance(v, str) for k,v in value["sources"].items())
                        and all(isinstance(k, str) and type(v) is int for k,v in value["versions"].items())):
                    return value
            except (ValueError, AttributeError):
                pass
            return {"sources": {}, "versions": {}, "invalid": True}
    return None


def _legacy_versions(root, month, raw):
    directory = Path(root) / "archives" / "extracts" / month
    paths = sorted(directory.glob("*-extracted.bean"),
                   key=lambda p: int(p.name.split("-",1)[0]) if p.name.split("-",1)[0].isdigit() else -1,
                   reverse=True)
    marker = ";; ─── 以下为提取产物原样副本（逐字节）───\n\n".encode("utf-8")
    for path in paths:
        archived = path.read_bytes()
        header, found, body = archived.partition(marker)
        if found and body == raw:
            text = header.decode("utf-8")
            versions = {key: int(value) for key,value in re.findall(
                r"^;;   ([a-z_]+): ([0-9]+)\s*$", text, re.M)}
            window = re.search(r"^;; month_window: v([0-9]+)\s*$", text, re.M)
            if window:
                versions["month_window"] = int(window[1])
            return versions
    return {}


def check(root, month, path=None, *, for_write=False, versions=None, is_closed=None):
    from core.adapters.extract_sections import extracted_sources, read_extract_trailer
    root = Path(root)
    path = Path(path) if path else root / "ledger" / f"extracted-{month}.bean"
    result = {"flag": False, "why": None, "changed": [], "missing": [], "basis": "absent"}
    if not path.is_file():
        return result
    if not for_write and is_closed is not None and is_closed(root, month):
        return {**result, "basis": "frozen"}
    recorded = read_manifest(path)
    inputs = (read_extract_trailer(path) or {}).get("inputs", {})
    sources = (recorded or {}).get("sources") or {name: _channel(name) for _line,name in extracted_sources(path)}
    used = required(sources, inputs)
    if not used and not sources and not (recorded or {}).get("invalid"):
        return {**result, "basis": "none"}
    saved = recorded["versions"] if recorded is not None else _legacy_versions(root, month, path.read_bytes())
    result["basis"] = "manifest" if recorded is not None else "archive"
    try:
        current = current_versions() if versions is None else versions
        if versions is None and any(str(cid).startswith('csv_') for cid in used):
            from core.community_statements import retained_versions
            current = retained_versions(root, month, current, names=sources)
    except Exception:
        current = {}
    used |= set(saved) if recorded is not None else set()
    result["missing"] = sorted(cid for cid in used if _unavailable(saved, cid) or _unavailable(current, cid))
    if any(not cid for cid in sources.values()) or (recorded or {}).get("invalid"):
        result["missing"].append("source_identity")
    result["changed"] = sorted(cid for cid in used if cid in saved and cid in current and saved[cid] != current[cid])
    result["flag"] = bool(result["missing"] or result["changed"])
    result["why"] = WHY_CHANGED if result["changed"] else WHY_MISSING if result["flag"] else None
    return result


def require_current(root, month):
    if check(root, month, for_write=True)["flag"]:
        raise OutdatedExtraction(MESSAGE)


def make_hook(registry, versions, *, report_path=..., collect=None):
    """Capture the importer actually selected, including empty auxiliary files."""
    identities = {id(imp): cid for cid,imp,_version in registry}
    versions = {**versions, **{cid: version for cid, _, version in registry if cid.startswith('csv_')}}
    def hook(extracted, existing_entries):
        target = os.environ.get(REPORT_ENV) if report_path is ... else report_path
        if target or collect is not None:
            sources = {Path(str(name)).name: identities.get(id(imp))
                       for name, _entries, _account, imp in extracted}
            payload = {"sources": sources, "versions": versions}
            if collect is not None:
                collect(payload)
            if target:
                Path(target).write_text(json.dumps(payload), encoding="utf-8")
        return extracted
    return hook
