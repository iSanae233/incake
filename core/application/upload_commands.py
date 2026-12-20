""



























import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

import yaml

from core.application import channel_catalogue as channels_mod
from core.adapters.upload_files import file_facts as _stat, file_snapshot, upload_receipts, visible_files as _visible_files
from core.contracts.errors import WalletError
from core.contracts.statement_csv import MISMATCH, StatementError, cash_account, rows as csv_rows
from core.statement_ownership import inspect_month
from core.contracts.source_formats import CREDENTIAL_EXT, WISE_STATEMENT_CHANNEL, window, wise_statement_period
from core.source_upload_state import (
    UploadError, _enrichment_rows, _month_or_raise, _multi_n,
)
from core import accounts_registry as registry_mod
from core.application import account_setup as setup_mod









MAX_UPLOAD_BYTES = 8 * 1024 * 1024

# 即使没有渠道声明这些扩展名也一律拒绝——凭据只允许存在于 config/secrets/。


# 每月一份内容指纹清单，点开头——beangulp 只认注册的文件名模式，不会被
# importer 识别；后缀 .yaml 又落在 CREDENTIAL_EXT 里，_visible_files 天然
# 把它排除在「账单资料」之外，不用额外过滤。P3 切片：原始记录级幂等的地基。
from core.contracts.operation_paths import UPLOAD_MANIFEST as MANIFEST_NAME
MANIFEST_VERSION = 1


class AlreadyExists(UploadError):
    ""


# ── 清单状态 ────────────────────────────────────────────────────

















def _manifest_path(d):
    return d / MANIFEST_NAME


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _load_manifest(d):
    """清单不存在、为空、或损坏（手改/半截写）都退回空清单——读取路径
    不该因为一份辅助元数据坏掉就把上传/删除炸成 500。"""
    p = _manifest_path(d)
    empty = {"version": MANIFEST_VERSION, "files": {}}
    if not p.exists():
        return empty
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return empty
    if not isinstance(data, dict):
        return empty
    files = data.get("files")
    return {"version": MANIFEST_VERSION,
            "files": files if isinstance(files, dict) else {}}


def _write_manifest(d, manifest):
    """整文件读-改-写（坑 39：清单形态本来就是映射，不是空清单 `[]` 的
    flow 形式，天然不会撞上「往空清单追加块序列」那个 ParserError）。
    原子写：.part → os.replace，半截清单不会被下一次读取当真。"""
    p = _manifest_path(d)
    tmp = p.with_name(p.name + ".part")
    body = yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False)
    try:
        tmp.write_text(body, encoding="utf-8", newline="\n")
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


# ── 落盘 ────────────────────────────────────────────────────────

def _check_version(expected, current):
    # None is reserved for legacy callers. An empty or stale version never matches.
    if expected is not None and expected != current:
        raise UploadError("原件已变化或不存在，请刷新页面核对当前文件后再操作。", "expected_version", 409)


def _community_statement(root, month, provider, account_id, data, preview_token, currency, identity, mapping):
    from core import community_statements as service

    try:
        binding, facts, summary = service.validate_upload(root, month, provider, account_id, data,
            currency=currency, identity=identity, mapping=mapping, allow_first=bool(preview_token))
    except StatementError as exc:
        raise UploadError(str(exc), "file") from None
    if binding["provider"] != provider or binding["account_id"] != account_id:
        raise UploadError("账单与选择的账户不一致，请重新选择。", "account_id", 409)
    if binding.get('managed_binding') or binding.get('versioned'):
        from core.application.statement_recovery import issued_months, month_sources
        if issued_months(root, month):
            raise UploadError('此账单影响已发行报表，请通过更正处理。', 'month', 409)
        source = next((row for row in month_sources(root, month) if row['account_id'] == account_id), None)
        first = binding.get('_pending') and binding.get('confirmed_rule')
        if binding.get('managed_binding') and (not source or source['blocking']
                or (not first and source['mode'] != 'automatic')):
            raise UploadError('请先核实原件并恢复本月自动导入。', 'account_id', 409)
    if binding.get("selection_version") and not preview_token:
        raise UploadError("请预览并确认这份账单的账户和币种。", "preview_token", 409)
    if preview_token is not None:
        try:
            service.verify_preview(root, month, binding, summary, preview_token)
        except StatementError as exc:
            raise UploadError(str(exc), "preview_token", 409) from None
    issue = service.replacement_issue(root, month, binding, facts, summary)
    if issue:
        raise UploadError(issue, "file", 409)
    return binding, summary


def _publish_community(root, binding, dest, version, data, manifest, previous):
    """Install the first association only after every check, under the same book lock."""
    from core import community_statements as service
    if not binding.get('_pending'):
        return _publish_statement(dest, version, data, manifest, previous)
    if version is not None:
        raise UploadError('该账户已有原件，请先核对原绑定。', 'account_id', 409)
    path = service._path(root)
    original = path.read_bytes() if path.exists() else None
    records = service.stored(root)
    if binding['account_id'] in records:
        raise UploadError(service.STALE, 'account_id', 409)
    records[binding['account_id']] = service._stored_record(binding)
    document = service._binding_file(records, root=root)
    from core.adapters.json_files import atomic_json, atomic_bytes
    try:
        atomic_json(path, document)
        return _publish_statement(dest, version, data, manifest, previous)
    except BaseException:
        # Never erase a concurrent writer's version, including on a post-rename failure.
        if path.exists() and service.stored(root) == records:
            if original is None:
                path.unlink()
            else:
                atomic_bytes(path, original)
        raise


def _community_manifest(root, month, dest, digest=None, size=None):
    # A receipt is part of the source proof. Never discard a damaged receipt
    # collection, or follow a redirected directory or staging file.
    directory = dest.parent
    if directory.resolve() != root.resolve() / "imports" / month:
        raise UploadError("账单目录不属于当前账本。", "file", 409)
    for target in (dest, _manifest_path(directory)):
        if target.is_symlink() or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1)):
            raise UploadError("原件或清单不是独立的普通文件。", "file", 409)
        staging = target.with_name(target.name + ".part")
        if staging.is_symlink() or staging.exists():
            raise UploadError("本月仍有未完成的上传，请先检查文件。", "file", 409)
    receipt = _manifest_path(directory)
    before = receipt.read_bytes() if receipt.exists() else None
    receipts = upload_receipts(directory)
    if receipts is None or any(not isinstance(r, dict) or not isinstance(r.get("history", []), list)
                               for r in receipts.values()):
        raise UploadError("原件清单无法核实，请先检查原件。", "file", 409)


    for other in _visible_files(directory) if digest else ():
        if other == dest or other.stat().st_size != size:
            continue
        # A withdrawn provider no longer appears in the live catalogue. The
        # retained receipt still marks this original as a statement, but its
        # recorded digest alone must never establish that the files are equal.
        known = (channels_mod.owner_of(other.name)[0] or {}).get("community_csv")
        retained = 'statement_summary' in receipts.get(other.name, {})
        if (known or retained) and file_snapshot(other)[1] == digest:
            raise UploadError("这份结单已上传到另一账户，请核对原件。", "account_id", 409)
    return {"version": MANIFEST_VERSION, "files": receipts}, before


def _publish_statement(dest, version, data, manifest, previous):
    """Stage both outputs before replacing anything, under the workspace lock.

    Install the receipt before touching the original. A receipt write or
    validation failure must leave the old file (and its version) alone.
    Keep the previous bytes until the last filesystem operation succeeds.
    """
    directory = dest.parent
    receipt = _manifest_path(directory)
    work = Path(tempfile.mkdtemp(prefix=".statement-", dir=directory.parent))
    keep = False

    def check_original():
        if (dest.is_symlink() or (dest.exists() and not dest.is_file())
                or (_stat(dest)["version"] if dest.exists() else None) != version):
            raise UploadError("原件已变化，请重新核对。", "expected_version", 409)

    def same_file(path, stamp, content):
        return (not path.is_symlink() and path.is_file()
                and os.path.samestat(path.stat(), stamp) and path.read_bytes() == content)

    try:
        staged = work / "incoming"
        backup = work / "original"
        prior = work / "receipt"
        if data is not None:
            staged.write_bytes(data)
            incoming = staged.stat()
        if previous is not None:
            prior.write_bytes(previous)
        _write_manifest(work, manifest)
        updated = _manifest_path(work)
        installed, receipt_bytes = updated.stat(), updated.read_bytes()
        check_original()
        if version is not None and data is not None:
            shutil.copy2(dest, backup)
        if (receipt.is_symlink() or (receipt.read_bytes() if receipt.exists() else None) != previous):
            raise UploadError("原件清单已有变化，请重新核对。", "file", 409)
        try:
            os.replace(updated, receipt)
            check_original()
            if data is None:
                os.replace(dest, backup)
                return None
            os.replace(staged, dest)
            if not same_file(dest, incoming, data):
                raise UploadError("原件已变化，请重新核对。", "expected_version", 409)
            return _stat(dest)
        except BaseException:
            try:
                # Restore only the entries published by this operation. Never
                # overwrite bytes placed at either path by another writer.
                if data is None and backup.exists():
                    if dest.exists() or dest.is_symlink():
                        keep = True
                    else:
                        os.replace(backup, dest)
                if data is not None and not staged.exists():
                    if not same_file(dest, incoming, data):
                        keep = True
                    elif version is None:
                        dest.unlink()
                    else:
                        os.replace(backup, dest)
                if not updated.exists():
                    if not same_file(receipt, installed, receipt_bytes):
                        keep = True
                    elif previous is None:
                        receipt.unlink()
                    else:
                        os.replace(prior, receipt)
                if keep:
                    raise UploadError("原件或清单被其他操作替换，请保留备份并核对。", "file", 409)
            except OSError as exc:
                keep = True
                raise UploadError("原件恢复未完成，请保留账单目录中的备份并核对。", "file", 409) from exc
            raise
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def save(root, month, channel_id, filename, data, overwrite=False, slot=None, account_id=None,
         *, lock, next_sequence, native_channels, upload_limit=MAX_UPLOAD_BYTES, expected_version=None, preview_token=None,
         currency=None, identity=None, mapping=None):
    with lock(root):
        return _save(root, month, channel_id, filename, data, overwrite, slot, account_id,
                     next_sequence=next_sequence, native_channels=native_channels, upload_limit=upload_limit, expected_version=expected_version,
                     preview_token=preview_token, currency=currency, identity=identity, mapping=mapping)


def _save(root, month, channel_id, filename, data, overwrite=False, slot=None, account_id=None,
          *, next_sequence, native_channels, upload_limit=MAX_UPLOAD_BYTES, expected_version=None, preview_token=None,
          currency=None, identity=None, mapping=None):
    """把一份账单存进 imports/<月>/，文件名由来源决定。"""
    root = Path(root)
    _month_or_raise(month)
    if channel_id == WISE_STATEMENT_CHANNEL and account_id is not None:
        raise UploadError("请从 Wise 期间结单入口上传，不必重新选择资金账户。", "account_id")
    asset = None
    community = (channels_mod.by_id(channel_id) or {}).get("community_csv")
    if community:
        if not isinstance(account_id, str) or not re.fullmatch(r"acct-[0-9]{4,}", account_id) or slot:
            raise UploadError("请选择这份 CSV 所属的已绑定账户。", "account_id")
    elif channel_id == "n26":
        from core import n26_binding, account_identity
        binding = n26_binding.get_binding(root)
        if not binding or month < binding["start_month"] or account_id != binding["account_id"] or slot:
            raise UploadError("请选择已启用 N26 月结单的账户与月份。", "account_id")
        accounts = account_identity.generate(root)
        if not any(row["id"] == account_id and n26_binding.eligible(row)
                   and binding["account"] in row["beancount_accounts"] for row in accounts):
            raise UploadError("N26 绑定账户当前不可用。", "account_id")
        if Path(filename or "").suffix.lower() != ".pdf" or not data.startswith(b"%PDF-"):
            raise UploadError("请选择银行下载的 N26 月结 PDF。", "file")
    elif account_id or (channel_id in channels_mod.MULTIPLE_WALLETS
                      and any(a.get('channel')==channel_id for a in setup_mod.valid_assets(root))):
        from core.wallet_catalogue import resolve

        try:
            asset,row=resolve(root,account_id,channel_id or None,slot)
        except WalletError as e:
            raise UploadError(str(e),e.field,e.status,e.options) from None
        channel_id,slot,account_id=asset['channel'],asset.get('slot'),row['id']

    if (filename or "").strip().lower() == MANIFEST_NAME:
        raise UploadError(
            f"{MANIFEST_NAME} 是系统维护的内容指纹清单，不接受上传", "file")

    c = channels_mod.by_id(channel_id)
    if c is None:
        raise UploadError(f"未知渠道：{channel_id}", "channel")
    if c.get("kind") != "file":
        raise UploadError(
            f"{c['name']} 识别时自动从 config/secrets/ 激活，"
            "凭据不经浏览器上传", "channel")

    ext = Path(filename or "").suffix.lower()
    if ext in CREDENTIAL_EXT:
        raise UploadError(
            "拒绝上传凭据类文件。密钥只允许存在于 config/secrets/", "file")
    allowed = [e.lower() for e in (c.get("ext") or [])]
    multi = channels_mod.is_multi(c)
    native_statement = c["id"] == WISE_STATEMENT_CHANNEL
    if multi and ext not in allowed:
        # 多文件渠道（截图）没有「通用 .csv」替代格式
        format_name = "结单" if native_statement else "图片"
        raise UploadError(
            f"{c['name']} 需要 {'/'.join(allowed)} {format_name}，"
            f"收到的是 {ext or '（无扩展名）'}", "file")
    # .csv 是每个文件渠道的通用替代格式（演示账单 / 通用 CSV 映射器约定）
    if ext not in allowed and ext != ".csv":
        raise UploadError(
            f"{c['name']} 需要 {'/'.join(allowed)}（或通用 .csv）文件，"
            f"收到的是 {ext or '（无扩展名）'}", "file")
    if not data:
        raise UploadError("文件是空的", "file")
    if len(data) > upload_limit:
        raise UploadError(
            f"文件 {len(data) / 1048576:.1f} MB，超过上限 "
            f"{upload_limit // 1048576} MB，应用读不了这么大的文件。"
            f"账单导出件通常只有几百 KB，请确认选的是{c['name']}的账单本身",
            "file")
    statement_account = None
    receipt_fields = {}
    if community:
        binding, summary = _community_statement(
            root, month, channel_id, account_id, data, preview_token, currency, identity, mapping)
        statement_account = binding["account"]
        name = channels_mod.statement_target(c, month, account_id)
        receipt_fields = {"statement_summary": summary}
    elif native_statement:
        try:
            start, end = window(month)
        except (ValueError, OverflowError):
            raise UploadError("请选择有效的结单月份。", "month") from None
        period = wise_statement_period(filename)
        if period != (start, end - datetime.timedelta(days=1)):
            raise UploadError("请选择本月 Wise 导出的原名 ZIP 或分币种 CSV，文件名须含本期起止日期。", "file")
        name = filename
    elif multi:
        _check_version(expected_version, None)  # numbered uploads only append
        return _save_multi(root, month, c, ext, data, next_sequence=next_sequence)
    else:
        try:
            name = (channels_mod.wallet_target(c,month,account_id) if asset and setup_mod.is_wallet_instance(asset)
                    else channels_mod.target_name(c, month, slot))
        except ValueError:
            raise UploadError(f"{c['name']} 分多个账号，上传时需要指明是哪一个", "slot")
    if c.get('account_statement'):
        count = sum(a.get('channel') == channel_id for a in setup_mod.valid_assets(root))
        if count > 1 and not account_id:
            raise UploadError('请选择这份结单所属的账户', 'account_id')
        if count and not account_id:
            # Compatibility for a new channel-addressed upload only. Never use
            # today's selection to backfill a receipt on an existing original.
            from core.wallet_catalogue import resolve
            try:
                asset, row = resolve(root, channel=channel_id, slot=slot)
            except WalletError as exc:
                raise UploadError(str(exc), exc.field, exc.status, exc.options) from None
            account_id = row['id']
        if account_id:
            accounts = setup_mod.asset_accounts(asset)
            if not accounts:
                raise UploadError('未找到所选账户的资金科目，请核对账户设置。', 'account_id')
            statement_account = accounts[0]
            if ext == '.csv':
                try:
                    if cash_account(csv_rows(data)) != statement_account:
                        raise StatementError(MISMATCH)
                except StatementError as exc:
                    raise UploadError(str(exc), 'account_id') from None
            try:
                statements = inspect_month(root, month)
            except StatementError as exc:
                raise UploadError(str(exc), 'account_id', 409) from None
            for original, reason in statements.errors.items():
                if channels_mod.owner_of(original)[0]['id'] == channel_id:
                    raise UploadError(reason, 'account_id', 409)
            name = statements.target(c, month, account_id, count > 1)
    if account_id and (c.get('account_statement') or channel_id == 'n26'):
        if account_id in native_channels(root):
            raise UploadError('请从本账户核对结单后再接收。', 'preview_token', 409)
    if account_id and not community and channel_id != "n26":
        _guard_wallet_document_owner(root,account_id,data)
    # 目录在文件名确定之后才建：失败的上传不该留下一个空月度目录，
    # known_months 会把它当成一个开了头的新月份
    d = root / "imports" / month
    canon = d / name
    # 上传的是 .csv 而规范名不是：按「规范名同名 + .csv」落盘（state()
    # 的清单匹配认这个变体）；反之亦然。同一渠道的两种格式互为替代，
    # 覆盖要确认、确认后旧格式一并清掉——不留两份都认领同一渠道的文件
    dest = canon if ext == canon.suffix.lower() else canon.with_suffix(ext)
    others = ([] if native_statement else
              [p for p in {canon, canon.with_suffix(".csv")} if p != dest and p.exists()])
    # 纵深防御：文件名由服务端生成，理论上越不了界；但路径穿越一旦发生
    # 就是往仓库任意位置写文件，这个断言是免费的。
    if dest.resolve().parent != d.resolve():
        raise UploadError("目标路径越界", "file")
    # 同样是免费断言：渠道生成的规范名不可能撞上清单自己的文件名，
    # 但万一将来哪个渠道模板手滑写成这个名字，别让它悄悄覆盖清单。
    if dest.name.lower() == MANIFEST_NAME:
        raise UploadError("目标文件名与系统清单冲突", "file")

    data_hash = _sha256_bytes(data)
    if community:
        manifest, previous_receipt = _community_manifest(root, month, dest, data_hash, len(data))
    else:
        manifest = _load_manifest(d)
    files_meta = manifest["files"]

    # 同一渠道的格式互换也会删除旧件。一份确认不能授权同时移除两份。
    existing = ([dest] if dest.exists() else []) + others
    if len(existing) > 1:
        raise UploadError("本月有多份不同格式的原件，请先核对并删除多余的文件。", "file", 409)
    if dest.is_symlink() or any(p.is_symlink() or not p.is_file() for p in existing):
        raise UploadError("目标不是普通文件", "file")
    dest_before = None
    if not existing:
        _check_version(expected_version, None)
    else:
        have = existing[0]
        facts, have_hash = file_snapshot(have)
        _check_version(expected_version, facts["version"])
        same_receipt = True
        if have == dest:
            old_meta = files_meta.get(dest.name) or {}
            if community:
                if (old_meta.get("source_account_id", account_id) != account_id
                        or old_meta.get("source_account", statement_account) != statement_account):
                    raise UploadError("原件的账户归属已变化，请核对原件。", "account_id", 409)
                same_receipt = (old_meta.get("source_account_id") == account_id
                                and old_meta.get("source_account") == statement_account
                                and old_meta.get("sha256") == have_hash
                                and old_meta.get("size") == facts["size"]
                                and old_meta.get("statement_summary") == summary)
            seq = old_meta.get("seq") if old_meta.get("sha256") == have_hash else None
            dest_before = (have_hash, facts["size"], seq)
        if have_hash == data_hash and same_receipt:
            # 同名同内容重传：不写文件、不要求 overwrite、也不碰清单——
            # 真正的零副作用，含清单本身在内
            return {"channel": c["id"], "slot": slot, "name": have.name,
                    **({'account_id':account_id} if account_id else {}),
                    "replaced": False, "unchanged": True, **facts, **receipt_fields}
        if not overwrite:
            raise AlreadyExists(
                f"本月已有 {have.name}（{facts['size']} 字节）。"
                "覆盖会替换掉已在账的原始凭证，需显式确认", "file")

        if community and not expected_version:
            raise UploadError("请刷新并核对现有原件后再替换。", "expected_version", 409)
        if community and have_hash == data_hash and not preview_token:
            raise UploadError("账单摘要已变化，请重新预览后确认。", "preview_token", 409)

    if statement_account and not community:
        # Freeze generated IDs before publishing an account-bound receipt.
        registry_mod.ensure(root)
        stored = registry_mod.index_by_instance(registry_mod.load(root))
        if stored.get(setup_mod.instance_key(asset), {}).get('id') != account_id:
            raise UploadError('无法保存结单的账户身份，请检查账本后重新上传。', 'account_id', 409)



    removed_names = {p.name for p in others}
    dup_of = next((nm for nm, meta in files_meta.items()
                   if nm not in removed_names and nm != dest.name
                   and meta.get("sha256") == data_hash), None)

    # 原子写：半个 PDF 落在 imports/ 里，identify 认不出，用户只会看到
    # 「这个月少一个渠道」而不知道是传坏了
    d.mkdir(parents=True, exist_ok=True)
    if not community:
        tmp = dest.with_name(dest.name + ".part")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        for p in others:
            p.unlink(missing_ok=True)




    history = []
    if dest_before is not None:
        old_sha, old_size, old_seq = dest_before
        prev_meta = files_meta.get(dest.name)
        history = list(prev_meta.get("history", [])) if prev_meta else []
        hist = {"sha256": old_sha, "size": old_size, "replaced_at": _now()}
        if old_seq is not None:
            hist["seq"] = old_seq
            if community and isinstance(prev_meta.get("statement_summary"), dict):
                hist["statement_summary"] = prev_meta["statement_summary"]
        history.append(hist)
    # 社区原件和清单一起暂存。失败时允许序号不连续，已发出的号不能复用。
    seq = next_sequence(root)
    files_meta[dest.name] = {"seq": seq,
                             **({'source_account_id':account_id} if account_id else {}),
                             **({'source_account':statement_account} if statement_account else {}),
                             **receipt_fields,
                             "sha256": data_hash, "size": len(data),
                             "uploaded_at": _now(), "history": history}
    for nm in removed_names:
        files_meta.pop(nm, None)
    if community:
        saved = _publish_community(root, binding, dest, facts["version"] if existing else None,
                                   data, manifest, previous_receipt)
    else:
        _write_manifest(d, manifest)
        saved = _stat(dest)

    result = {"channel": c["id"], "slot": slot, "name": dest.name,
              **({'account_id':account_id} if account_id else {}),
              "seq": seq, "replaced": bool(overwrite), **saved, **receipt_fields}
    if dup_of:
        result["duplicate_of"] = dup_of
    return result


def _guard_wallet_document_owner(root,account_id,data):
    """An identical statement cannot silently create money in another account."""
    from core.wallet_catalogue import file_account

    rows=registry_mod.generate(root)
    row=next((r for r in rows if r['id']==account_id),None)
    if not row:
        return
    channel = row['source'].get('channel')
    bank = (channels_mod.by_id(channel) or {}).get("account_statement")
    if not bank and channel not in channels_mod.MULTIPLE_WALLETS:
        return
    assets=setup_mod.valid_assets(root)
    digest=_sha256_bytes(data)
    for directory in sorted((Path(root)/'imports').glob('*')):
        if directory.is_symlink() or not channels_mod.MONTH_RE.fullmatch(directory.name):
            continue
        for existing in _visible_files(directory):
            if existing.is_symlink() or _sha256_bytes(existing.read_bytes())!=digest:
                continue
            owner=file_account(root,existing.name,assets=assets,rows=rows)
            provider,_=channels_mod.owner_of(existing.name)
            if provider and provider.get('account_statement') and (
                    provider['id'] == channel or channels_mod.statement_identity(existing.name)):
                statements = inspect_month(root, directory.name)
                if existing.name in statements.errors:
                    raise UploadError(statements.errors[existing.name], 'account_id', 409)
                if key := statements.bound.get(existing.name):
                    owner = key[1]
            if owner and owner!=account_id:
                raise UploadError('这份账单已属于另一个账户，请核对归属；没有重复记账', 'account_id',409)
            if owner is None and provider and provider['id'] in channels_mod.MULTIPLE_WALLETS:
                raise UploadError('已有相同账单的账户归属尚未核实，请先处理原文件', 'account_id',409)


def _save_multi(root, month, c, ext, data, *, next_sequence):
    ""







    d = root / "imports" / month
    manifest = _load_manifest(d) if d.is_dir() else {
        "version": MANIFEST_VERSION, "files": {}}
    files_meta = manifest["files"]
    data_hash = _sha256_bytes(data)
    mine, used_n = [], set()
    for f in _visible_files(d):
        owner, _slot = channels_mod.owner_of(f.name)
        if owner is None or owner["id"] != c["id"]:
            continue
        used_n.add(_multi_n(f.name))
        mine.append(f)
    for nm in files_meta:
        owner, _slot = channels_mod.owner_of(nm)
        if owner is not None and owner["id"] == c["id"]:
            used_n.add(_multi_n(nm))
    for f in mine:
        facts, have = file_snapshot(f)
        if have == data_hash:
            return {"channel": c["id"], "slot": None, "name": f.name,
                    "replaced": False, "unchanged": True, **facts}
    n = max(used_n | {0}) + 1
    try:
        name = channels_mod.target_name(c, month, n=n, ext=ext)
    except ValueError:
        raise UploadError(
            f"{c['name']} 本月已经有 {len(mine)} 份，到上限了。请先删掉"
            "传错或重复的几份", "file")
    d.mkdir(parents=True, exist_ok=True)
    dest = d / name
    if dest.exists() or dest.is_symlink():
        raise UploadError("目标文件已存在，请刷新页面核对原件。", "file", 409)
    if dest.resolve().parent != d.resolve() or dest.name.lower() == MANIFEST_NAME:
        raise UploadError("目标路径越界", "file")
    dup_of = next((nm for nm, meta in files_meta.items()
                   if meta.get("sha256") == data_hash), None)
    tmp = dest.with_name(dest.name + ".part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    seq = next_sequence(root)
    files_meta[dest.name] = {"seq": seq, "sha256": data_hash, "size": len(data),
                             "uploaded_at": _now(), "history": []}
    _write_manifest(d, manifest)
    result = {"channel": c["id"], "slot": None, "name": dest.name,
              "seq": seq, "replaced": False, **_stat(dest)}
    if dup_of:
        result["duplicate_of"] = dup_of
    return result


def remove(root, month, name, *, lock, expected_version=None):
    with lock(root):
        return _remove(root, month, name, expected_version)


def _remove(root, month, name, expected_version):
    ""
    root = Path(root)
    _month_or_raise(month)
    if not name or "/" in name or "\\" in name or name in (".", "..") \
            or Path(name).name != name:
        raise UploadError(f"文件名非法：{name}", "name")
    if name.lower() == MANIFEST_NAME:
        raise UploadError(f"{MANIFEST_NAME} 是系统维护的内容指纹清单，"
                          "不由上传页删除", "name")
    if Path(name).suffix.lower() in CREDENTIAL_EXT:
        raise UploadError("凭据文件不由上传页管理", "name")
    d = root / "imports" / month
    dest = d / name
    if (d.resolve() != root.resolve() / "imports" / month
            or dest.is_symlink() or dest.resolve().parent != d.resolve()):
        raise UploadError("目标路径越界", "name")
    if not dest.is_file():
        _check_version(expected_version, None)
        raise UploadError(f"本月没有这个文件：{name}", "name")
    version = _stat(dest)["version"]
    _check_version(expected_version, version)
    identity = channels_mod.statement_identity(name)
    if identity and identity[0].startswith("csv_"):
        from core.application.statement_recovery import issued_months, managed
        from core.community_statements import stored
        binding = stored(root, month).get(identity[1], {})
        if (identity[1] in managed(root) or binding.get('versioned')) and issued_months(root, month):
            raise UploadError('该原件影响已发行报表，请通过更正处理。', 'month', 409)
        manifest, previous_receipt = _community_manifest(root, month, dest)
        manifest["files"].pop(name, None)
        _publish_statement(dest, version, None, manifest, previous_receipt)
        return {"deleted": name}
    dest.unlink()
    # 清单同步：条目直接摘除——被删的文件不再有「当前内容」，history
    # 语义上也没有下一个版本可挂靠，保留残影只会让清单说谎。清单原本
    # 就没有这条（存量月份 / 从未写过）时不额外创建，维持惰性建档。
    manifest = _load_manifest(d)
    if name in manifest["files"]:
        manifest["files"].pop(name)
        _write_manifest(d, manifest)
    return {"deleted": name}


# ── 识别复核 ────────────────────────────────────────────────────









REASON_CODES = ("ok", "pdf_locked", "xlsx_unparseable", "unsupported",
                "period_mismatch", "parse_failed", "ocr_unavailable")

_DIAG_PREFIX = "DIAGNOSE "



_UNKNOWN_CARD = re.compile(r"^AssertionError: Unknown card number ([0-9A-Za-z]+)")


def _secret_needs(c):
    return [n for n in ((c or {}).get("needs") or []) if n.get("secret")]


def _reason(code, name, month, owner, res):
    """原因码 → `{code, detail, action, channel?, log?}`（产品语言）。"""
    cname = (owner or {}).get("name") or "这个账户"
    source = (owner or {}).get("source")
    redo = f"请从「{source}」重新导出后重新上传" if source else "请重新导出后重新上传"
    log = (res or {}).get("log")
    r = {"code": code, "detail": "", "action": None}
    if owner:
        r["channel"] = owner["id"]
    shot = channels_mod.is_enrichment(owner)
    if code == "ok":
        imp_cid = (res or {}).get("channel")
        if shot:
            n = ((res or {}).get("enrich") or {}).get("items", 0)
            r["detail"] = f"已识别为{cname}，这张读出 {n} 条交易"
            return r
        r["detail"] = f"已识别为{cname}的账单" if owner or imp_cid else "已识别"
        return r
    if code == "ocr_unavailable":
        r["detail"] = ((res or {}).get("detail")
                       or "这台电脑读不了截图里的文字。截图不影响账单入账，"
                          "只是商户名补不上")
        r["action"] = ("update_app"
                       if str(log or "").startswith("winrt") else None)
        return r
    if shot and code == "unsupported":
        r["detail"] = ("这张图里没有读出任何一条交易，可能不是「交易记录」页的"
                       "截图，或截得太模糊。请重新截图后上传")
        r["action"] = "reupload"
        return r
    if shot and code == "parse_failed":
        r["detail"] = "这张图片打不开，可能已损坏。请重新截图后上传"
        r["action"] = "reupload"
        if log:
            r["log"] = log
        return r
    if code == "period_mismatch":
        theirs = channels_mod.filename_month(name) or "别的月份"
        r["detail"] = (f"这份文件是 {theirs} 的{cname}账单，却放在了 {month}。"
                       f"请把它删掉，到 {theirs} 重新上传")
        r["action"] = "reupload"
        return r
    if code == "pdf_locked":
        if _secret_needs(owner):
            never = log == "no_candidates"
            r["detail"] = (
                f"这份{cname} PDF 设有打开密码，"
                + ("还没有保存过它的密码" if never else
                   "已保存的密码都打不开它（银行可能换了密码规则）")
                + f"。请到「账户」页的「补充信息」里为{cname}填写最新的 PDF "
                  "打开密码并保存，然后回到这里重新识别")
            r["action"] = "update_password"
        else:
            r["detail"] = (f"这份{cname} PDF 设有打开密码，应用读不了加密的"
                           f"结单。{redo}（选不带密码的版本）")
            r["action"] = "reupload"
        return r
    if code == "xlsx_unparseable":
        r["detail"] = ("这份 Excel 账单在当前版本的应用里打不开。请更新到最新"
                       "版本后重新识别")
        r["action"] = "update_app"
        if log:
            r["log"] = log
        return r
    if code == "parse_failed":
        if str(log or '').startswith('StatementError:'):
            r.update(detail=str(log).split(':', 1)[1].strip(), action='reupload')
            return r
        if str(log or '').startswith('WalletSourceError:'):
            r['detail']=str(log).split(':',1)[1].strip()
            return r
        alipayhk_check = (res or {}).get("alipayhk_reconcile") or {}
        if alipayhk_check.get("blocking"):
            r["detail"] = alipayhk_check.get("notice") or "AlipayHK 核对未完成，请补充相关账单后重新识别"
            r["action"] = "reupload"
            return r
        m = _UNKNOWN_CARD.match(log or "")
        if m:
            # 账单里有一笔用账本没登记的卡付的钱（坑 188）：重新导出解决不了
            # 问题，叫人去重传是把人往错的方向上指——如实说缺哪张卡
            tail = m.group(1)
            r["detail"] = (f"{cname}的账单里有用尾号 {tail} 的卡付的钱，但账本里"
                           f"还没有这张卡，读不下去。请先在「账户」页把这张卡登记"
                           f"成账户（卡号后四位 {tail}），再回到这里重新识别")
            r["action"] = None
        else:
            r["detail"] = (f"认出了这是{cname}的账单，但读到一半出错了。请确认"
                           f"上传的是原始导出件（没有被其他软件打开再另存），{redo}")
            r["action"] = "reupload"
        if log:
            r["log"] = log
        return r
    # unsupported
    if log == "too_large":
        r["detail"] = (f"文件超过 8 MB，应用不读这么大的文件。请确认传的是"
                       f"{cname}的账单本身，{redo}")
    elif owner:
        r["detail"] = (f"这份文件的内容不像{cname}的账单，可能传错了文件。"
                       f"{redo}")
    else:
        r["detail"] = ("认不出这份文件属于哪个账户，识别与入账都会忽略它。"
                       "请删掉它，到对应账户下重新上传")
    r["action"] = "reupload"
    return r


def _diagnose_doc(stdout):
    line = next((ln for ln in reversed((stdout or "").splitlines())
                 if ln.startswith(_DIAG_PREFIX)), None)
    if line is None:
        return None
    try:
        doc = json.loads(line[len(_DIAG_PREFIX):])
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _parse_diagnose(stdout):
    doc = _diagnose_doc(stdout)
    if doc is None:
        return None
    return {f.get("name"): f for f in (doc.get("files") or [])
            if isinstance(f, dict)}


def identify(root, month, scripts_root=None, timeout=300):
    """跑真 importer 复核：这些文件谁认得出、认不出**为什么**。

    每份文件给 `reason: {code, detail, action}`（原因码见 `REASON_CODES`），
    任何一份不是 `ok` 即顶层 `blocking: true`——前端据此禁用「下一步」
    （B-54 第二件：从前认不出只显示「无法读取」，下一步照样放行）。

    **期间**：文件名月份与目录不符直接报 `period_mismatch`；内容里夹着别的
    月份（多月合并导出）由提取链按目标月筛掉，这里把筛掉的条数如实报出来
    （`window`/`notice`，不阻断）。
    """
    root = Path(root)
    _month_or_raise(month)
    d = root / "imports" / month
    # Bind the result to the input seen before diagnosis, never a later replacement.
    originals = {f.name: _stat(f) for f in _visible_files(d)}
    names = list(originals)
    if not names:
        return {"month": month, "ran": False, "files": [], "blocking": False,
                "detail": "本月还没有任何账单文件"}

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"            # 坑 2：中文 Windows 默认 GBK
    env["PYTHONIOENCODING"] = "utf-8"
    env["LEDGER_MONTH"] = month







    env["LEDGER_ROOT"] = str(root)
    try:
        # `diagnose` 子命令（import.py → importers/diagnose.py）：逐份文件给
        # 认领结果 + 原因码，末行 `DIAGNOSE {json}`。显式列文件而不是给目录：
        # 只诊断 `_visible_files` 认作「账单资料」的那些（清单/凭据副本不算）
        proc = subprocess.run(
            [sys.executable, "import.py", "diagnose", *[str(d / n) for n in names]],
            cwd=str(scripts_root or root), env=env, capture_output=True,
            # 一次性读完整输出，不是按字节偏移增量解码，故 replace 不会像
            # 坑 25 那样把汉字永久毁掉并让偏移漂移
            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise UploadError(f"识别超时（{timeout}s）", "identify")

    doc = _diagnose_doc(proc.stdout)
    diag = _parse_diagnose(proc.stdout)
    statements = inspect_month(root, month)
    files = []
    for name in names:
        res = (diag or {}).get(name)
        owner, _slot = channels_mod.owner_of(name)
        shot = channels_mod.is_enrichment(owner)
        fm = channels_mod.filename_month(name)
        if owner and fm and fm != month:
            code = "period_mismatch"
        elif name in statements.errors:
            code = 'parse_failed'
            res = {'log': 'StatementError: ' + statements.errors[name]}
        elif res is None:
            # 子进程整个没跑通（拿不到报告行）：不知道就是不知道，按「读到
            # 一半出错」报，并把 stderr 末几行留在顶层 stderr_tail 供排障
            code = "parse_failed"
            res = {"log": "diagnose_unavailable"}
        else:
            code = res.get("code") if res.get("code") in REASON_CODES \
                else "unsupported"
        row = {"name": name, **originals[name],
               **({'account_id':channels_mod.wallet_filename(name)['account_id']}
                  if channels_mod.wallet_filename(name) else {}),
               "recognized": bool((res or {}).get("recognized")),
               "importer": (res or {}).get("importer"),
               "reason": _reason(code, name, month, owner, res)}
        if name in statements.bound:
            row['account_id'] = statements.bound[name][1]
        if name in statements.summaries:
            row["statement_summary"] = statements.summaries[name]
        win = (res or {}).get("window") or None
        row["window"] = ({k: win[k] for k in ("kept_txns", "other_month_txns",
                                              "other_month_by_month",
                                              "other_month_records")}
                         if win else None)
        row["notice"] = (win or {}).get("notice") or None
        row["alipayhk_reconcile"] = (res or {}).get("alipayhk_reconcile") or None
        # 辅助单据（截图）：角色 + 本张读出几条。账单文件两键都是固定值
        # （`source` / null），形状对全部文件一致，前端不用判键存在
        row["role"] = (channels_mod.ROLE_ENRICHMENT if shot
                       else channels_mod.ROLE_SOURCE)
        row["enrich"] = ((res or {}).get("enrich") or None) if shot else None
        files.append(row)

    out = {"month": month, "ran": True, "files": files,
           # 辅助单据读不了不挡「下一步」：它只补商户名，账单照样入账
           "blocking": bool(((doc or {}).get('alipayhk_reconcile') or {}).get('blocking'))
                        or any(f["reason"]["code"] != "ok" for f in files
                               if f["role"] != channels_mod.ROLE_ENRICHMENT),
           "exit_code": proc.returncode,
           "unrecognized": [f["name"] for f in files if not f["recognized"]],
           "stderr_tail": "\n".join((proc.stderr or "").splitlines()[-8:])}


    out["enrich"] = (doc or {}).get("enrich") or None
    out["alipayhk_reconcile"] = (doc or {}).get("alipayhk_reconcile") or None
    out["payment_reconciliation"] = (doc or {}).get("payment_reconciliation") or None
    if (out["alipayhk_reconcile"] or {}).get("blocking"):
        out["blocking"] = True
    if (out["payment_reconciliation"] or {}).get("blocking"):
        out["blocking"] = True
    return out
