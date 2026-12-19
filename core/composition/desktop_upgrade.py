"""Offline, additive desktop data migrations. Package versions never imply a schema bump."""
from contextlib import ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

import yaml

from core.adapters.json_files import atomic_json
from core.adapters.root_lock import locked
from core.domain.workspace_names import ID_RE

SCHEMA = 1
STEPS = {}
MARKER = "desktop-schema.json"


def schema(home):
    path = home / MARKER
    if path.is_symlink():
        raise ValueError("数据版本文件不可用。")
    if not path.exists():
        return 1
    doc = json.loads(path.read_text())
    value = doc.get("schema") if isinstance(doc, dict) else None
    if type(value) is not int or value < 1:
        raise ValueError("无法识别数据版本。")
    return value


def inventory(root):
    device = root.stat().st_dev
    files = {}
    for path in root.rglob("*"):
        info = path.lstat()
        name = path.relative_to(root).as_posix()
        if info.st_dev != device or path.is_symlink():
            raise ValueError("升级目录含外部链接或挂载点。")
        if stat.S_ISDIR(info.st_mode):
            files[name] = None
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            with path.open("rb") as f:
                files[name] = hashlib.file_digest(f, "sha256").hexdigest()
        else:
            raise ValueError("升级目录含不支持的文件。")
    return files


def registered(home):
    if home.resolve() != home or (home / "registry.yaml").is_symlink():
        raise ValueError("数据目录已变化。")
    if any(os.path.lexists(home / f) for f in ("desktop.lock", "registry.yaml.part")):
        raise ValueError("请先退出桌面程序并完成未结束的登记。")
    doc = yaml.safe_load((home / "registry.yaml").read_bytes())
    books = {}
    for row in doc["ledgers"]:
        lid = row["id"]
        path = home / "ledgers" / lid
        if (not ID_RE.fullmatch(lid) or lid in books or lid == "demo" or path.resolve() != path
                or str(path) != row["root"] or not (path / "main.bean").is_file()
                or os.path.lexists(path / "runs/.lock")):
            raise ValueError("账本暂时不可升级，请检查登记、文件和进行中的任务。")
        books[lid] = path
    if doc["main"] != "main" or "main" not in books or doc.get("version") != 1:
        raise ValueError("账本登记不完整。")
    return books


def _relocate(source, output):
    # Only carry forward verified identities when we copied the whole tree.
    from core.composition.desktop_selection import DesktopSelection
    old = DesktopSelection(source)
    if not old.path.exists():
        return
    doc = old._record()
    for lid, row in doc["books"].items():
        if not ID_RE.fullmatch(lid) or not isinstance(row, dict):
            raise ValueError("无法核实账本身份。")
        original = source / "ledgers" / lid
        if original.is_dir() and row.get("physical") == old.fingerprint(lid, original):
            row["physical"] = old.fingerprint(lid, output / "ledgers" / lid)
    atomic_json(DesktopSelection(output).path, doc)


def _swap(home, staged):
    if sys.platform != "darwin":
        raise RuntimeError("需要 macOS 原子目录交换。")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(home), os.fsencode(staged), 2):  # RENAME_SWAP
        raise OSError(ctypes.get_errno(), "未能原子切换数据目录。")


def prepare(home, *, target=SCHEMA, steps=STEPS, check_only=False):
    """No work for current formats. Each reviewed step adds files to staged books only."""
    home = Path(home)
    current = schema(home)
    if current == target:
        return None
    if current > target or any(v not in steps for v in range(current, target)):
        raise ValueError("此版本不支持当前数据格式，请使用兼容的应用版本。")
    if check_only:
        raise ValueError("需先完成数据升级。")
    with ExitStack() as locks:
        locks.enter_context(locked(home))
        books = registered(home)
        for path in sorted(books.values()):
            locks.enter_context(locked(path))
        if schema(home) != current or registered(home) != books:
            raise ValueError("升级期间账本已变化。")
        before = inventory(home)
        required = sum((home / name).stat().st_size for name, digest in before.items() if digest)
        if shutil.disk_usage(home.parent).free < 2 * required + 16 * 1024**2:
            raise OSError("空间不足，原账本已保留。")
        folder = Path(tempfile.mkdtemp(dir=home.parent, prefix=".incake-backup-"))
        backup, staged = folder / "backup", folder / "staged"
        shutil.copytree(home, backup, symlinks=True)
        if inventory(backup) != before:
            raise ValueError("备份校验失败。")
        atomic_json(folder / "manifest.json", dict(home=str(home), schema=current, entries=before))
        shutil.copytree(backup, staged, symlinks=True)
        for version in range(current, target):
            for lid in books:
                steps[version](staged / "ledgers" / lid)
        atomic_json(staged / MARKER, {"schema": target})
        after = inventory(staged)
        if any(k != MARKER and (k not in after or after[k] != v) for k, v in before.items()):
            raise ValueError("迁移改变了已有账本文件。")
        if registered(home) != books or inventory(home) != before or inventory(backup) != before:
            raise ValueError("备份与账本不一致。")
        _relocate(home, staged)
        _swap(home, staged)
        return folder


def restore(home, folder):
    """Restore only to the exact, absent location after parking the newer directory."""
    home, folder = Path(home), Path(folder)
    if (os.path.lexists(home) or home.resolve() != home or folder.resolve() != folder
            or folder.parent != home.parent or not folder.name.startswith(".incake-backup-")):
        raise ValueError("请先单独保留新版数据，并核实恢复位置。")
    manifest = json.loads((folder / "manifest.json").read_bytes())
    source = folder / "backup"
    if (source.is_symlink() or manifest["home"] != str(home)
            or inventory(source) != manifest["entries"] or schema(source) != manifest["schema"]):
        raise ValueError("备份不可用。")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        output = Path(tmp) / "verified"
        shutil.copytree(source, output, symlinks=True)
        if inventory(output) != manifest["entries"]:
            raise ValueError("恢复副本校验失败。")
        if sys.platform != "darwin":
            raise RuntimeError("需要 macOS 独占恢复。")
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(output), os.fsencode(home), 4):
            raise OSError(ctypes.get_errno(), "原路径不可用。")
