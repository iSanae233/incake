"""Read narrowly scoped prior-month WeChat wallet description evidence."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from dataclasses import replace
from core.adapters.prior_source_files import (
    _checked_read, _previous_dir, _relative, _target_month, _shot_inventory,
    input_dependencies as read_enrichment_dependencies, prior_paths, prior_shot_paths,
)
from core.contracts.storage_values import ReadChangedError

from importers import wechat_multi
from importers.wallet_evidence import REFUND_WINDOW_DAYS, WalletEvidence


from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["wallet_history"]
_ACCOUNTS = {
    "wechat-main": "Assets:CN:WeChat:Main",
    "wechat-alt": "Assets:CN:WeChat:Alt",
}



def input_dependencies(root, month, *, storage=None):
    """Preserve the standalone importer's exact account and history fingerprints."""
    from core.instance_config import card_accounts

    return read_enrichment_dependencies(root, month, read_card_accounts=card_accounts, storage=storage)


@_checked_read
def load_shots(root, month, parse=None, *, storage=None):
    """Read through the normal screenshot parser; keep original relative refs."""
    from importers.wechathk_shots import read_shots
    # The parser may depend on external state; its closure is not certified.
    # It is invoked once, unchanged. Own byte hashes are observed separately by
    # input_dependencies, not by repeating OCR to discover dependencies.
    paths = prior_shot_paths(root, month, storage=storage)
    changed = []
    def tracked_parse(path):
        try:
            return parse(path)
        except ReadChangedError as exc:
            changed.append(exc)
            raise
    result = read_shots(paths, parse=tracked_parse if parse is not None else None)
    if changed:
        raise changed[0]  # read_shots' legacy broad catch must not bless a race.
    refs = {path.name: _relative(root, path) for path in paths}
    result["docs"] = [(refs[name], doc) for name, doc in result["docs"]]
    result["files"] = {refs[name]: state for name, state in result["files"].items()}
    result["errors"] = [
        {"source": name, "detail": "前月微信香港截图无法完整读取，请核对原件"}
        for name, state in result["files"].items()
        if state["code"] != "ok" or state.get("unreadable", 0)]
    declared, inventory_failed = _shot_inventory(root, month, storage=storage)
    existing = {path.name for path in paths}
    result["errors"].extend({"source": _relative(root, _previous_dir(root, month) / name),
                             "detail": "前月已上传的微信香港截图缺失，请恢复原件"}
                            for name in declared if name not in existing)
    if inventory_failed and paths:
        result["errors"].append({"source": _relative(root, _previous_dir(root, month) / ".uploads.yaml"),
                                 "detail": "前月截图来源记录无法读取，请核对历史原件"})
    return result


def _window(month):
    first = _target_month(month)
    return first - timedelta(days=REFUND_WINDOW_DAYS), first


@_checked_read
def load(root, month, config, *, storage=None):
    """Read eligible prior files and return only auxiliary wallet evidence."""
    lower, upper = _window(month)
    paths = prior_paths(root, month, storage=storage)
    evidence, errors = [], []
    files = [_relative(root, path) for path in paths]

    for path in paths:
        relative = _relative(root, path)
        from core.contracts.source_formats import wallet_filename
        parsed=wallet_filename(path.name)
        if parsed:
            from importers import wallet_instances
            asset=next((a for a in config["_wallet_reads"].instances(root) if a['account_id']==parsed['account_id']),None)
            try:
                if not asset:
                    raise ValueError('unknown source')
                importer=wallet_instances.Importer(config,root,asset)
                if not importer.identify(str(path)):
                    raise ValueError('unrecognized')
                importer.extract(str(path),evidence_only=True)
                evidence.extend(replace(item,source=relative) for item in importer.wallet_evidence_for(str(path))
                                if lower<=item.date<upper)
            except ReadChangedError:
                raise
            except Exception:
                errors.append({'source':relative,'detail':'前月钱包账户的原始账单或归属资料无法读取，请核对该账户'})
            continue
        if path.name.lower().startswith("alipay-"):
            try:
                from importers.alipay_order_evidence import read
                rows = read(path, config) if storage is None else read(path, config, storage=storage)
                evidence.extend(replace(item,source=relative) for item in rows
                                if lower <= item.date < upper)
            except ReadChangedError:
                raise
            except Exception:
                errors.append({"source":relative,"detail":"前月支付宝订单无法读取，请核对原件"})
            continue
        for token, account in _ACCOUNTS.items():
            if token not in path.name.lower():
                continue
            try:
                importer = wechat_multi.Importer(config, token, account)
                if not importer.identify(str(path)):
                    errors.append({"source":relative,"detail":"前月微信账单无法识别，请核对原件"})
                    break
                importer.extract(str(path))
                file_evidence = []
                for item in importer.wallet_evidence_for(str(path)):
                    if (isinstance(item, WalletEvidence)
                            and lower <= item.date < upper):
                        file_evidence.append(replace(item, source=relative))
                evidence.extend(file_evidence)
            except ReadChangedError:
                raise
            except Exception as exc:
                # Exception text may contain statement data; report only its type.
                errors.append({"source": relative,
                               "detail": "前月微信账单无法读取，请核对原件"})
            break

    evidence.sort(key=lambda item: (item.date, item.time, item.serial,
                                    item.wallet_account, item.account,
                                    item.source, item.amount, item.currency,
                                    item.payee, item.narration))
    return {"evidence": tuple(evidence), "files": files, "errors": errors,
            "dependencies": (input_dependencies(root, month) if storage is None else
                             input_dependencies(root, month, storage=storage))}


def _identity(item):
    if not item.serial:
        return None
    return item.serial, item.wallet_account, item.account, item.kind, item.amount > 0


def _facts(item):
    return (item.date, item.time, item.amount, item.currency,
            item.payee, item.narration, item.settlement_state)


def deduplicate(evidence):
    """Collapse exact serial overlaps; suppress entire conflicting identities."""
    ordered = sorted((item for item in evidence
                      if isinstance(item, WalletEvidence)),
                     key=lambda item: (item.source, item.date, item.time,
                                       item.serial, item.wallet_account,
                                       item.account, item.amount, item.currency,
                                       item.payee, item.narration))
    groups = {}
    no_serial = []
    for item in ordered:
        identity = _identity(item)
        if identity is None:
            no_serial.append(item)
        else:
            groups.setdefault(identity, []).append(item)

    kept = list(no_serial)
    duplicates = conflicts = 0
    for identity in sorted(groups):
        rows = groups[identity]
        facts = {_facts(item) for item in rows}
        if len(facts) > 1:
            conflicts += 1
            continue
        kept.append(rows[0])
        duplicates += len(rows) - 1
    kept.sort(key=lambda item: (item.date, item.time, item.serial,
                                item.wallet_account, item.account, item.source,
                                item.amount, item.currency, item.payee, item.narration))
    return {"evidence": tuple(kept), "duplicates": duplicates,
            "conflicts": conflicts}
