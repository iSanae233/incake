""














from contextlib import contextmanager
from pathlib import Path

from core.contracts.credential_values import CredentialConflict, CredentialError, VerificationFailed
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.contracts.source_formats import API_FILES
from core.domain.broker_accounts import IBKR_ACCOUNT
import hashlib
import os
import tempfile
import uuid

import yaml

from core.application import channel_catalogue as ch


def _unverified():
    return {"state": "unverified", "checked_at": None, "code": None, "message": None}


def _metadata(root, files):
    try:
        doc = files.read_verification(root)
        if doc.get("version") == 1 and isinstance(doc.get("records"), dict):
            return doc
    except (OSError, ValueError, AttributeError):
        pass
    return {"version": 1, "records": {}, "revisions": {}}


def _records(root, files):
    return _metadata(root, files)["records"]


def _fingerprint(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError:
        raise CredentialError("凭据文件无法读取，请检查账本目录的访问权限。") from None


def _verification(record, fingerprint, configured):
    if not isinstance(record, dict):
        return _unverified()
    value = (record or {}).get("verification", {})
    if (not configured or not fingerprint or (record or {}).get("fingerprint") != fingerprint
            or not isinstance(value, dict) or set(value) != set(_unverified())
            or value["state"] not in ("verified", "limited", "failed")
            or not all(isinstance(value[key], str) for key in ("checked_at", "code", "message"))):
        return _unverified()
    return dict(value)


def _write_records(root, records, channel, files):
    metadata = _metadata(root, files)
    revisions = dict(metadata.get("revisions") or {})
    revisions[channel] = uuid.uuid4().hex
    files.write_verification(root, {"version": 1, "records": records, "revisions": revisions})


def _snapshot(root, cid, path, files):
    metadata = _metadata(root, files)
    return _fingerprint(path), metadata["records"].get(cid), (metadata.get("revisions") or {}).get(cid)


def _guard(root, require_write):
    from core.wallet_catalogue import assert_ready
    assert_ready(root)
    require_write(root)


def _current(root, cid, path, snapshot, require_write, files):
    _guard(root, require_write)
    if _snapshot(root, cid, path, files) != snapshot:
        raise CredentialConflict("凭据或验证结果已有变化，请重新读取后再验证。", "values")


def _dir(root):
    return Path(root) / "config" / "secrets"


def _file(root, channel):
    name = channel.get("secret_file")
    if not name:
        raise CredentialError(f"{channel.get('id')} 不需要凭据", "channel")
    # 纵深防御：文件名来自注册表而非请求，但越界一次就是往任意位置写文件
    p = (_dir(root) / name)
    if p.parent.resolve() != _dir(root).resolve():
        raise CredentialError("目标路径越界", "channel")
    return p


def status(root, cid=None, *, files):
    """每个接口类来源配没配。**不含任何值。**"""
    out = []
    records = _records(root, files)
    for c in ch.api_channels():
        if cid and c["id"] != cid:
            continue
        p = _dir(root) / (c.get("secret_file") or "")
        have = p.is_file() and p.stat().st_size > 0
        missing = []
        if have:
            try:
                # 兼容加密与旧明文两种形态；解不开（换机器）按未配置处理
                d = yaml.safe_load(files.read_secret_file(p)) or {}
                missing = [f["key"] for f in (c.get("creds") or [])
                           if not str(d.get(f["key"], "")).strip()]
            except Exception:
                missing = [f["key"] for f in (c.get("creds") or [])]
        configured = bool(have and not missing)
        try:
            fingerprint = _fingerprint(p) if configured else None
        except CredentialError:
            fingerprint = None
        out.append({
            "channel": c["id"], "name": c["name"],
            "configured": configured,
            "verification": _verification(records.get(c["id"]), fingerprint, configured),
            "missing": missing,
            "fields": [{k: f.get(k) for k in ("key", "label", "placeholder", "secret")}
                       for f in (c.get("creds") or [])],
            "howto": c.get("howto"),
            **{key: c[key] for key in ("limited_hint", "limited_hint_en") if c.get(key)},
        })
    return out


def _write_secret(path, text, field=None, *, files):
    try:
        files.write_secret_file(path, text)
    except files.SecretboxError as exc:
        raise CredentialError(str(exc), field) from None
    except OSError:
        raise CredentialError("无法保存凭据，请检查磁盘空间和账本目录的写入权限后重试。", field) from None


def _validate(cid, values):
    c = ch.by_id(cid)
    if c is None or c.get("kind") != "api":
        raise CredentialError(f"{cid} 不是需要凭据的来源", "channel")

    if not isinstance(values, dict):
        raise CredentialError("请提供完整的凭据信息。", "values")
    payload = {}
    for f in (c.get("creds") or []):
        raw = values.get(f["key"], "")
        if isinstance(raw, bool) or not isinstance(raw, (str, int)):
            raise CredentialError(f"请检查{f['label']}的格式。", f["key"])
        v = str(raw or "").strip()
        if not v:
            raise CredentialError(f"请填写{f['label']}", f["key"])
        payload[f["key"]] = v

    return c, payload


def _adopt(root, cid, path, payload, verification, files):
    """Publish the metadata first. Until the ciphertext matches, it is unverified."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".verified-", suffix=".part", dir=path.parent)
    os.close(fd)
    staged = Path(name)
    previous = _records(root, files)
    try:
        _write_secret(staged, yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), files=files)
        records = {**previous, cid: {"fingerprint": _fingerprint(staged), "verification": verification}}
        _write_records(root, records, cid, files)
        try:
            os.replace(staged, path)
        except OSError:
            # A failed rollback can only leave a fingerprint mismatch, which
            # status renders as unverified. The old secret is never truncated.
            try:
                _write_records(root, previous, cid, files)
            except OSError:
                pass
            raise
    except OSError:
        raise CredentialError("无法保存凭据，请检查磁盘空间和写入权限后重试。") from None
    finally:
        staged.unlink(missing_ok=True)


def _saved_payload(cid, path, files):
    stored = yaml.safe_load(files.read_secret_file(path))
    _, payload = _validate(cid, stored)
    if cid == "ibkr" and IBKR_ACCOUNT in stored:
        account = stored[IBKR_ACCOUNT]
        if not isinstance(account, str) or not account.strip():
            raise CredentialError("无法确认已保存的 IBKR 账户，请核对原连接。", "values")
        payload[IBKR_ACCOUNT] = account
    return payload


def save(root, cid, values, *, require_write, verify, lock, files):
    c, payload = _validate(cid, values)
    path = _file(root, c)
    with lock(root):
        _guard(root, require_write)
        before = _snapshot(root, cid, path, files)
        if cid == "ibkr" and before[0]:
            try:
                old = _saved_payload(cid, path, files)
            except (OSError, ValueError, files.SecretboxError, yaml.YAMLError):
                raise CredentialError("无法核对已保存的 IBKR 账户，请检查原连接。", "values") from None
            if IBKR_ACCOUNT in old:
                payload[IBKR_ACCOUNT] = old[IBKR_ACCOUNT]
    verification = verify(cid, payload)
    with lock(root):
        _current(root, cid, path, before, require_write, files)
        if verification["state"] not in ("verified", "limited"):
            raise VerificationFailed(verification)
        if files.is_encrypted_file(path):
            try:
                existing = _saved_payload(cid, path, files)
            except (OSError, ValueError, files.SecretboxError, CredentialError):
                existing = None
            if existing == payload:
                records = _records(root, files)
                records[cid] = {"fingerprint": before[0], "verification": verification}
                try:
                    _write_records(root, records, cid, files)
                except OSError:
                    raise CredentialError("无法保存验证结果，请检查写入权限后重试。") from None
                return next(s for s in status(root, cid, files=files))
        _adopt(root, cid, path, payload, verification, files)
        return next(s for s in status(root, cid, files=files))


def verify_saved(root, cid, *, require_write, verify, lock, files):
    c = ch.by_id(cid)
    if c is None or c.get("kind") != "api":
        raise CredentialError("请选择需要验证的在线来源。", "channel")
    path = _file(root, c)
    with lock(root):
        _guard(root, require_write)
        try:
            payload = _saved_payload(cid, path, files)
        except (OSError, ValueError, files.SecretboxError, CredentialError):
            raise CredentialError("请先填写并保存完整凭据。", "values") from None
        before = _snapshot(root, cid, path, files)
        bind_account = cid == "ibkr" and IBKR_ACCOUNT not in payload
    verification = verify(cid, payload)
    with lock(root):
        _current(root, cid, path, before, require_write, files)
        if bind_account and verification["state"] == "verified" and IBKR_ACCOUNT in payload:
            _adopt(root, cid, path, payload, verification, files)
            return next(s for s in status(root, cid, files=files))
        records = _records(root, files)
        records[cid] = {"fingerprint": before[0], "verification": verification}
        try:
            _write_records(root, records, cid, files)
        except OSError:
            raise CredentialError("无法保存验证结果，请检查写入权限后重试。") from None
        return next(s for s in status(root, cid, files=files))


# ── 文件渠道的密码类实例参数（中行流水 PDF 打开密码）────────────────
#
# 渠道注册表 `needs` 里 `secret: true` 的字段（今天只有 boc 的
# `pdf_password`）。它们**只进加密库**，不落 `setup.yaml`：解析子进程
# （`config/config.py`）读的就是 `<数据根>/config/secrets/pdf.yaml` 的
# `passwords` 列表，vendor `open_pdf` 逐个试。此前界面填的密码被
# `core/setup._validate` 明文写进 setup.yaml，而解析器只读加密库——两边
# 从未接通（B-54 第五件），界面上「已配置」，中行结单照样认不出。
#
# 三条纪律：
#   · **追加不替换**：换了密码规则的新 PDF 要新密码，旧月份 PDF 归档重放
#     仍要旧密码；库是候选列表，不是「当前密码」。去重按字符串全等。
#   · **只进不出**：对外只回答「库里有没有候选」（布尔），永不回值；
#     日志/异常文案里也只出现条数，不出现值。
#   · **密文库读不开就拒写**：换机器/换用户后 DPAPI 解不开的库，追加时
#     不能当空库整份覆盖（那会把别处还能解开的旧密码一起毁掉）。
NEED_SECRET_STORES = {"pdf_password": ("pdf.yaml", "passwords")}


def _need_store(root, key):
    try:
        name, field = NEED_SECRET_STORES[key]
    except KeyError:
        raise CredentialError(f"{key} 没有登记加密存放位置，拒绝保存", key)
    p = _dir(root) / name
    if p.parent.resolve() != _dir(root).resolve():
        raise CredentialError("目标路径越界", key)
    return p, field


def _read_doc(p, files):
    """库文件整份（dict）。文件不存在 = 空库。解不开时抛
    `files.SecretboxError`，由调用方决定按「未配置」还是拒写处理。"""
    if not p.is_file() or p.stat().st_size == 0:
        return {}
    doc = yaml.safe_load(files.read_secret_file(p)) or {}
    return doc if isinstance(doc, dict) else {}


def _read_store(p, field, files):
    """库里现有的候选（字符串列表）。"""
    vals = _read_doc(p, files).get(field) or []
    if not isinstance(vals, list):
        vals = [vals]
    return [str(v) for v in vals if str(v).strip()]


def add_need_secrets(root, pairs, *, files):
    """把 `[(need_key, value), …]` 追加进各自的加密库。返回**新增条数**。

    空值忽略（空串不是密码，也不表示「清空」——库是候选列表，清空单条
    没有意义，且会让旧月份 PDF 再也打不开）。已在库里的值不重复追加。
    没有任何新增时**不写文件**（mtime 不动），幂等。
    """
    by_key = {}
    for key, value in pairs:
        v = str(value or "").strip()
        if v:
            by_key.setdefault(key, []).append(v)
    added = 0
    for key, values in by_key.items():
        p, field = _need_store(root, key)
        try:
            doc = _read_doc(p, files)
            have = _read_store(p, field, files)
        except Exception:
            raise CredentialError(
                "现存的密码库打不开，请先恢复原有凭据的读取权限；"
                "为免覆盖掉它，本次没有保存新密码", key)
        new = [v for v in dict.fromkeys(values) if v not in have]
        if not new:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        # 只动这一个键，库里别的键原样保留
        _write_secret(
            p, yaml.safe_dump({**doc, field: have + new}, allow_unicode=True,
                              sort_keys=False), key, files=files)
        added += len(new)
    return added


def need_secret_configured(root, key, *, files):
    """该密码类字段的加密库里有没有至少一条候选。**只回布尔**。

    库是按账本存一份、给该类全部实例共用的（vendor 对每份加密 PDF 逐个
    试全部候选），所以同渠道两张卡的「配没配」答案相同——这是实情，不是
    简化：解析时也不分是哪张卡填的。解不开（换机器）按未配置处理，与
    `status()` 同口径。
    """
    try:
        p, field = _need_store(root, key)
        return bool(_read_store(p, field, files))
    except Exception:
        return False


def migrate(root, *, files):
    """把 config/secrets/ 里遗留的明文 YAML 就地加密。幂等。

    返回处理的文件名列表；Linux / 无明文时为空。由应用启动时调用
    （scripts/webapp.py 主进程入口），CLI 路径无需它——读取侧本就兼容
    明文，save() 写入的又都是加密形态。
    """
    return files.migrate_dir(_dir(root))


def clear(root, cid, *, require_write, lock, files):
    """删掉某个来源的凭据。"""
    c = ch.by_id(cid)
    if c is None or c.get("kind") != "api":
        raise CredentialError(f"{cid} 不是需要凭据的来源", "channel")
    with lock(root):
        _guard(root, require_write)
        p = _file(root, c)
        records = _records(root, files)
        records.pop(cid, None)
        try:
            _write_records(root, records, cid, files)
            p.unlink(missing_ok=True)
        except OSError:
            raise CredentialError("无法清除凭据，请检查写入权限后重试。") from None
        return next(s for s in status(root, cid, files=files))



def source_fingerprint(root, month, channel, *, files):
    """Observe only the stored credential fingerprint for source selection."""
    correction_month(month)
    if channel not in API_FILES:
        raise CredentialError("没有可供识别的在线来源。", "channel")
    return files.source_fingerprint(root, month, channel)


def _require_source_lease(workspace, month, stages, files):
    lease, live, owns = files.read_source_lease(workspace)
    if live or os.environ.get("LEDGER_RUN_ID") or os.environ.get("LEDGER_WRITE_LEASE"):
        if not owns or lease.get("month") != month or lease.get("stage") not in stages:
            raise CorrectionError("当前任务不能使用本月的来源凭据。", code="source_credential_scope", status=409)


@contextmanager
def _source_credential_scope(root, month, *, admit_source, lock, files):
    """Bind credential delivery to the same workspace and active extraction."""
    correction_month(month)
    with lock(root) as workspace:
        admit_source(workspace,month)
        _require_source_lease(workspace, month, {"extract", "all"}, files)
        yield workspace


def _source_credential_path(root, relative):
    path = root / relative
    if path.resolve() != path:
        raise CorrectionError("来源凭据位置不属于当前账本的指定文件。", code="source_credential_scope", status=409)
    return path


def source_pdf_passwords(root, month, *, purpose, require_read, lock, files):
    """Read only this workspace's PDF password candidates for a local source step."""
    stages = {
        "recognition": {"extract", "all"},
        "diagnosis": {"extract", "all", "close", "book"},
    }[purpose]
    if month is not None:
        correction_month(month)
    relative = Path("config/secrets") / NEED_SECRET_STORES["pdf_password"][0]
    workspace = Path(root).resolve()
    path = _source_credential_path(workspace, relative)
    if not path.is_file():
        return []
    with lock(workspace) as physical:
        _require_source_lease(physical, month, stages, files)
        require_read(physical)
        path = _source_credential_path(physical, relative)
        try:
            return _read_store(path, NEED_SECRET_STORES["pdf_password"][1], files)
        except (OSError, ValueError, yaml.YAMLError, files.SecretboxError):
            raise CredentialError("结单密码库暂时无法读取。") from None


def _source_paths(root, month, name):
    return (_source_credential_path(root, Path("config/secrets") / name),
            _source_credential_path(root, Path("imports") / month / name))


@contextmanager
def provision_source_job(root, month, channel, *, admit_source, lock, files):
    ""
    if channel not in API_FILES:
        raise CredentialError("该来源没有可供识别使用的凭据。")
    with tempfile.TemporaryDirectory(prefix="ledger-source-credentials-") as temporary:
        with _source_credential_scope(root, month, admit_source=admit_source, lock=lock, files=files) as workspace:
            configured, supplied = _source_paths(workspace, month, API_FILES[channel])
            if configured.is_file():
                path = Path(temporary) / month / configured.name
                path.parent.mkdir()
                try:
                    files.write_secret_file(path, files.read_secret_file(configured))
                except (OSError, ValueError, files.SecretboxError) as error:
                    raise CredentialError("来源凭据暂时无法使用。") from error
            else:
                path = supplied if supplied.is_file() else None
        yield path


class _SourceCopies(list):
    """The original compatibility list plus the fingerprints of owned copies."""

    def __init__(self, root, month, copies, *, lock):
        super().__init__(copies)
        self.root = root
        self.month = month
        self.fingerprints = dict(copies)
        self.lock = lock


def _copy_identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino, _fingerprint(path)


def _release_source_files(root, month, copies):
    for name in API_FILES.values():
        relative = Path("imports") / month / name
        original = copies.get(root / relative)
        if original is not None:
            try:
                path = _source_credential_path(root, relative)
                if _copy_identity(path) == original:
                    path.unlink()
            except (OSError, CredentialError, CorrectionError):
                continue


def remove_stale_source_copies(root, month, *, admit_source, lock, files):
    """Verify both values before removing only prior managed credentials."""
    with _source_credential_scope(root, month, admit_source=admit_source, lock=lock, files=files) as workspace:
        removed = []
        for name in API_FILES.values():
            configured, copy = _source_paths(workspace, month, name)
            if not (configured.exists() and copy.is_file()):
                continue
            try:
                if files.read_secret_file(configured) != files.read_secret_file(copy):
                    continue
                copy.unlink()
            except Exception:                         # an unreadable copy is not ours to remove
                continue
            removed.append(name)
        return removed


def activate_source_copies(root, month, *, admit_source, lock, files):
    """Prepare the owned copies required by the legacy whole-directory parser."""
    with _source_credential_scope(root, month, admit_source=admit_source, lock=lock, files=files) as workspace:
        copies = {}
        try:
            for name in API_FILES.values():
                configured, copy = _source_paths(workspace, month, name)
                if configured.exists() and not copy.exists():
                    files.write_secret_file(copy, files.read_secret_file(configured))
                    copies[copy] = _copy_identity(copy)
        except BaseException:
            _release_source_files(workspace, month, copies)
            raise
        return _SourceCopies(workspace, month, copies, lock=lock)


def deactivate_source_copies(copied):
    if isinstance(copied, _SourceCopies):
        with copied.lock(copied.root) as workspace:
            if workspace == copied.root:
                _release_source_files(workspace, copied.month, copied.fingerprints)
