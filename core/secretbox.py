""


















import base64
import ctypes
import os
from pathlib import Path
import sys
import tempfile

import yaml

# 绑定到本应用的附加熵——不是秘密，只防其他 DPAPI 使用方误用此 blob
_ENTROPY = b"ledger-secretbox-v1"
_HEADER = "# ledger-secret v1（Windows DPAPI 加密，仅当前用户可解；勿手改）\n"
_UI_FORBIDDEN = 0x01


from core.contracts.errors import SecretboxError


def is_available():
    return os.name == "nt" or sys.platform == "darwin"


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _crypt(raw, protect):
    """DPAPI 加/解密一段字节。只在 Windows 上可调用。"""
    if os.name != "nt":
        raise SecretboxError("DPAPI 仅在 Windows 可用")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32


    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return _BLOB(len(b), ctypes.cast(buf, ctypes.c_void_p)), buf

    inp, _keep_in = blob(raw)          # buf 引用须活过调用，勿内联
    ent, _keep_ent = blob(_ENTROPY)
    out = _BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None,
            _UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise SecretboxError(
            "DPAPI 加密失败" if protect else
            "DPAPI 解密失败——凭据是在别的用户/机器上加密的，请重新填写")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _wrapped_doc(text):
    """Recognize protected envelopes while preserving legacy plain YAML reads."""
    try:
        doc = yaml.safe_load(text)
    except Exception:
        return None
    if isinstance(doc, dict):
        if set(doc) in ({"dpapi"}, {"macos_keychain"}):
            return doc
        if set(doc) & {"dpapi", "macos_keychain"}:
            raise SecretboxError("凭据加密文件的结构无效，请重新填写。")
    return None


def read_secret_file(path):
    """Decrypt a protected file, with legacy plaintext compatibility."""
    text = Path(path).read_text(encoding="utf-8")
    doc = _wrapped_doc(text)
    if doc is None:
        return text
    if "macos_keychain" in doc:
        if sys.platform != "darwin":
            raise SecretboxError("这是 Mac 钥匙串保护的凭据，请在 Mac 上读取或重新填写。")
        from core import secretbox_macos
        envelope = doc["macos_keychain"]
        if (not isinstance(envelope, dict) or set(envelope) != {"version", "key_id", "ciphertext"}
                or envelope["version"] != 1):
            raise SecretboxError("凭据加密文件的结构无效，请重新填写。")
        try:
            encrypted = base64.b64decode(envelope["ciphertext"], validate=True)
            return secretbox_macos.decrypt(envelope["key_id"], encrypted).decode("utf-8")
        except (ValueError, TypeError, UnicodeError):
            raise SecretboxError("凭据加密文件的内容无效，请重新填写。") from None
    if os.name != "nt":
        raise SecretboxError(f"{Path(path).name} 是 Windows 加密凭据，"
                             "本平台无法解密，请重新填写")
    return _crypt(base64.b64decode(doc["dpapi"]), protect=False).decode("utf-8")


def write_secret_file(path, plain_text):
    """Encrypt before writing any bytes, then atomically replace the target."""
    p = Path(path)
    if sys.platform == "darwin":
        from core import secretbox_macos
        if p.exists():
            # Never silently replace an inaccessible envelope during an upgrade.
            existing = p.read_text(encoding="utf-8")
            if _wrapped_doc(existing) is not None:
                read_secret_file(p)
            elif existing.startswith("# ledger-secret"):
                raise SecretboxError("原凭据已损坏，文件已保留。")
        key_id, ciphertext = secretbox_macos.encrypt(plain_text.encode("utf-8"))
        content = "# ledger-secret v2（macOS 钥匙串保护）\n" + yaml.safe_dump({
            "macos_keychain": {"version": 1, "key_id": key_id,
                               "ciphertext": base64.b64encode(ciphertext).decode("ascii")}})
    elif is_available():
        b64 = base64.b64encode(
            _crypt(plain_text.encode("utf-8"), protect=True)).decode("ascii")
        content = _HEADER + yaml.safe_dump({"dpapi": b64})
    else:
        content = plain_text
    fd, name = tempfile.mkstemp(prefix=p.name + ".", suffix=".part", dir=p.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def is_encrypted_file(path):
    try:
        return _wrapped_doc(Path(path).read_text(encoding="utf-8")) is not None
    except Exception:
        return False


def migrate_dir(dirpath):
    """把目录下遗留的明文 YAML 凭据就地加密；返回处理的文件名列表。幂等。

    只碰 .yaml/.yml——.pem 等按路径被具体消费方直接读取，包装反而破坏。
    解析不了的文件保留原件；Linux 演示环境为空操作。
    """
    if not is_available():
        return []
    d = Path(dirpath)
    if not d.is_dir():
        return []
    done = []
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".yaml", ".yml"):
            continue
        text = p.read_text(encoding="utf-8")
        if not text.strip() or _wrapped_doc(text) is not None:
            continue
        try:
            doc = yaml.safe_load(text)
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        write_secret_file(p, text)
        done.append(p.name)
    return done
