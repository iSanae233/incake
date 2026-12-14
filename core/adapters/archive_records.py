"""Immutable archive names and manifest observations, independent of reporting."""
import hashlib
import json
import os
from pathlib import Path

import re

import yaml
from core import read_context
from core.contracts.errors import CorrectionError


from core.contracts.archive_paths import (
    ARCHIVES, MANIFEST, STATEMENTS, ArchiveError, _NAME_RE, archive_dir, archives_root,
    inputs_root, is_archive_name, month_root,
)


def load_manifest(adir):
    """读一版归档的 manifest；不存在或读不动返回 None。"""
    p = Path(adir) / MANIFEST
    if read_context.path_kind(p) != "file":
        return None
    try:
        doc = read_context.yaml_document(p)
    except yaml.YAMLError:
        return None
    return doc if isinstance(doc, dict) else None



def safe_archive_path(root,path):
    base=(Path(root)/'archives').resolve();path=Path(path)
    if not path.resolve().is_relative_to(base) or path.resolve()==base:
        raise CorrectionError('回收路径超出报表归档范围',code='retention_path_invalid',status=409)
    current=path
    while current!=base and current.is_relative_to(base):
        if current.is_symlink() or (hasattr(current,'is_junction') and current.is_junction()):
            raise CorrectionError('报表归档中存在链接路径，未进行回收',code='retention_path_invalid',status=409)
        current=current.parent
    return path


@read_context.cached("archive-editions", copy=True)
def issued_editions(root, month):
    """Return readable edition manifests in numeric order for a single month."""
    folder = month_root(root, month)
    if read_context.path_kind(folder) != "directory":
        return []
    editions = []
    for path in read_context.directory_members(folder):
        if _NAME_RE.fullmatch(path.name) and read_context.path_kind(path) == "directory":
            manifest = load_manifest(path)
            if manifest is not None:
                editions.append((path.name, manifest))
    return sorted(editions, key=lambda edition: int(edition[0][1:]))


def latest_archive(root, month):
    editions = issued_editions(root, month)
    return editions[-1][0] if editions else None


def list_archives(root, month=None):
    """归档清单 `[{month, archive, created_at, watermark}]`，按月/版本升序。

    忽略 `.part` 残骸与缺 manifest 的目录——列举者只认「一次成立的结账」。
    """
    base = archives_root(root)
    if read_context.path_kind(base) != "directory":
        return []
    months = [month] if month else sorted(
        p.name for p in read_context.directory_members(base)
        if read_context.path_kind(p) == "directory" and re.fullmatch(r"[0-9]{4}-[0-9]{2}", p.name))
    out = []
    for m in months:
        for name, doc in issued_editions(root, m):
            out.append({"month": doc.get("month", m), "archive": name,
                        "created_at": doc.get("created_at"),
                        "watermark": doc.get("watermark")})
    return out


def has_accounting_inputs(frozen):
    return read_context.path_kind(frozen/'main.bean') == 'file'


def manifest_digest(root, month, name):
    manifest = archive_dir(root,month,name)/MANIFEST
    return hashlib.sha256(read_context.file_bytes(manifest)).hexdigest()



def read_archive(root, month, name):
    """一版归档的物化报表 + 元信息；不存在返回 None。

    `{"statements": {...}, "month", "archive", "created_at", "watermark"}`。
    """
    if not is_archive_name(name):
        return None
    adir = month_root(root, month) / name
    doc = load_manifest(adir)
    sp = adir / STATEMENTS
    if doc is None or read_context.path_kind(sp) != "file":
        return None
    return {"statements": json.loads(read_context.file_bytes(sp).decode("utf-8")),
            "month": doc.get("month", month), "archive": name,
            "created_at": doc.get("created_at"),
            "watermark": doc.get("watermark")}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk(base):
    """base 下全部文件的相对 posix 路径，排序。

    用 os.walk 而不是 `Path.rglob("*")`：报表目录里有 `.policy.digest`
    这类点开头的哨兵文件，通配符的隐藏文件语义随实现漂移，清点名单
    不能建在「大概会匹配上」之上。
    """
    base = Path(base)
    out = []
    for dirpath, _dirnames, filenames in os.walk(base):
        for name in filenames:
            p = Path(dirpath) / name
            out.append(p.relative_to(base).as_posix())
    return sorted(out)


def verify(adir, *, manifest=None):
    ""





    adir = Path(adir)
    doc = load_manifest(adir) if manifest is None else manifest
    if doc is None:
        return [{"path": MANIFEST, "problem": "missing",
                 "expected": None, "actual": None}]
    listed = doc.get("files") or {}
    out = []
    for rel in sorted(listed):
        meta = listed[rel] or {}
        p = adir / rel
        if not p.is_file():
            out.append({"path": rel, "problem": "missing",
                        "expected": meta.get("sha256"), "actual": None})
            continue
        got = _sha256(p)
        if got != meta.get("sha256"):
            out.append({"path": rel, "problem": "modified",
                        "expected": meta.get("sha256"), "actual": got})
    for rel in _walk(adir):
        if rel != MANIFEST and rel not in listed:
            out.append({"path": rel, "problem": "extra",
                        "expected": None, "actual": _sha256(adir / rel)})
    return out


@read_context.fresh()
def read_verified_edition(adir):
    """Read the original statement bytes only after checking their archive."""
    adir = Path(adir).resolve()
    if (adir / MANIFEST).is_symlink():
        raise ArchiveError("发行清单是链接，无法安全重放")
    manifest = load_manifest(adir)
    if manifest is None:
        raise ArchiveError(f"{adir} 不是一版完整归档（缺 {MANIFEST}）")
    files = manifest.get("files")
    if not isinstance(files, dict) or STATEMENTS not in files:
        raise ArchiveError("发行档案缺少可核验的物化报表")
    if any(not isinstance(name, str) or not name or Path(name).is_absolute()
           or ".." in Path(name).parts or not isinstance(value, dict)
           for name, value in files.items()):
        raise ArchiveError("发行档案文件清单格式无效")
    if any(path.is_symlink() for path in adir.rglob("*")):
        raise ArchiveError("发行档案包含链接，无法安全重放")
    if differences := verify(adir, manifest=manifest):
        raise ArchiveError(f"发行档案完整性校验失败：{differences[0]['path']}")
    expected = manifest.get("watermark")
    if expected is not None:
        values = "".join(f"{name[len('inputs/'):]}\t{files[name]['sha256']}\n"
                         for name in sorted(files) if name.startswith("inputs/"))
        if hashlib.sha256(values.encode("utf-8")).hexdigest() != expected:
            raise ArchiveError("发行档案输入水位校验失败")
    saved = (adir / STATEMENTS).read_bytes()
    if hashlib.sha256(saved).hexdigest() != files[STATEMENTS]["sha256"]:
        raise ArchiveError("已发行报表在校验期间变化")
    return manifest, saved
