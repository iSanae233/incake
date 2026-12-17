"""Shared runtime-only copy boundary for desktop, portable and hosted builds."""
import ast
import hashlib
from io import StringIO
import json
from pathlib import Path
import re
import stat
import subprocess
import tokenize


# Only top-level imports are forbidden. The rewritten vendor adapters may still
# use the same names inside their own package.
LEGACY_MODULES = ("beancount", "beangulp", "fava", "beanprice", "beanquery", "pymupdf",
                  "fitz", "tariochbctools", "camelot")
LEGACY_DISTS = frozenset((*LEGACY_MODULES, "camelot-py", "pymupdfb"))
RUNTIME_PINS = {"pdfminer-six": "20260107", "ibflex": "1.1"}
IMPORTER_LICENSE = Path("importers/LICENSE-tariochbctools.txt")
CONNECTORS = Path("incake_connectors")
CONNECTOR_LICENSE_SHA256 = "d475c0939f8929ebd829a934129fc8ac1bab42a9e4e9d4cae917054fadbd03ee"


def dist_key(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def reject_legacy_files(directory):
    """Catch stale package directories even when their metadata is gone."""
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        name = path.name.lower()
        if name.endswith((".dist-info", ".egg-info")):
            name = re.split(r"-(?=\d)", path.stem.lower(), maxsplit=1)[0]
        if dist_key(name) in LEGACY_DISTS or name.split(".", 1)[0] in LEGACY_MODULES:
            raise ValueError(f"运行环境含遗留依赖：{path.name}，请使用全新运行环境")


# Sent to the target interpreter without adding either the builder or app to
# its search path. Never import a legacy module, even one with broken imports.
RUNTIME_PROBE = f'''
import importlib.metadata, importlib.util, re
installed = {{re.sub(r"[-_.]+", "-", d.name).lower(): d.version
             for d in importlib.metadata.distributions() if d.name}}
legacy = set(installed).intersection({sorted(LEGACY_DISTS)!r})
legacy.update(name for name in {LEGACY_MODULES!r} if importlib.util.find_spec(name) is not None)
if legacy:
    raise RuntimeError("运行环境含遗留依赖：" + ", ".join(sorted(legacy)))
for name, version in {RUNTIME_PINS!r}.items():
    if installed.get(name) != version:
        raise RuntimeError(f"运行环境需要 {{name}}=={{version}}")
import flask, yaml, pdfminer.high_level, ibflex
from pdfminer.cmapdb import CMapDB
for cmap in ("UniGB-UCS2-H", "UniCNS-UCS2-H"):
    CMapDB.get_cmap(cmap)
'''


# Run only after the candidate app is on sys.path, never in the dependency probe.
CONNECTOR_PROBE = '''
import hashlib, json
notice = app / "incake_connectors" / "LICENSE"
if notice.is_symlink() or hashlib.sha256(notice.read_bytes()).hexdigest() != "__CONNECTOR_LICENSE__":
    raise RuntimeError("社区 CSV 许可声明与受审版本不符")
from core import community_statements
from incake_connectors import check, institutions, manual_csv
for module in (community_statements, check, institutions, manual_csv):
    if not Path(module.__file__).resolve().is_relative_to(app.resolve()):
        raise RuntimeError(f"应用模块未来自候选：{module.__name__}")
institutions.validate_directory()
if manual_csv.template("en").decode("utf-8-sig").strip() != "Date,Description,Amount":
    raise RuntimeError("无法读取手记模板")
formats = json.loads((app / "incake_connectors/catalog.json").read_bytes())["formats"]
expected = {(f["id"], f["revision"], f["mapping_sha256"]) for f in formats}
from core.adapters import csv_trials
if not Path(csv_trials.__file__).resolve().is_relative_to(app.resolve()):
    raise RuntimeError("试读目录模块未来自候选")
trial_entries = csv_trials.directory()['formats']
if not trial_entries or any("header" in f["template"]["layout"] or "product" in f["template"]
                            for f in trial_entries):
    raise RuntimeError("试读目录为空或包含未核实的表头、产品")
if not csv_trials.available():
    raise RuntimeError("受限 CSV 解析服务自检未通过")
channels = community_statements.providers()
if (not channels or len(channels) != len(formats) or
        {(p["format_id"], p["mapping_revision"], p["mapping_sha256"]) for p in channels} != expected):
    raise RuntimeError("社区 CSV 渠道与发布清单不符")
'''.replace("__CONNECTOR_LICENSE__", CONNECTOR_LICENSE_SHA256)


def _source(root, relative):
    if relative.anchor or '..' in relative.parts or not relative.parts:
        raise ValueError("发布源路径越界")
    source = root
    for part in relative.parts:
        source = source / part
        try:
            info = source.lstat()
        except OSError as exc:
            raise ValueError(f"发布源不可用：{relative}") from exc
        if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
            raise ValueError(f"发布源不能经过链接：{relative}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"发布源必须是独立的普通文件：{relative}")
    return source


def _tracked(root, *paths):
    return {Path(p) for p in subprocess.check_output(
        ['git', 'ls-files', '-z', '--', *paths], cwd=root).decode('utf-8').split('\0') if p}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("社区 CSV 发布文件含重复键")
    return result


def connector_payload(root):
    """Read only catalog-pinned files. Never discover or execute contributor code."""
    tracked = _tracked(root, str(CONNECTORS))
    payload = {}

    def include(name):
        relative = CONNECTORS / name
        if relative not in tracked:
            raise ValueError(f"社区 CSV 发布文件未纳入版本管理：{relative}")
        payload[relative] = _source(root, relative).read_bytes()
        return payload[relative]

    if hashlib.sha256(include('LICENSE')).hexdigest() != CONNECTOR_LICENSE_SHA256:
        raise ValueError("社区 CSV 许可声明与受审版本不符")
    include('__init__.py')
    include('check.py')
    # Handwritten entries stay available independently of the selection of
    # institution exports. Do not include converters, tests or bank samples.
    include('manual_csv.py')
    include('institutions.py')
    include('institutions.json')
    index = include('catalog.json')
    if len(index) > 262144:
        raise ValueError("社区 CSV 发布清单超出运行时上限")
    catalog = json.loads(index.decode('utf-8'), object_pairs_hook=_unique_object)
    if (not isinstance(catalog, dict) or set(catalog) != {'version', 'formats'}
            or type(catalog['version']) is not int or catalog['version'] != 1
            or not isinstance(catalog['formats'], list) or not catalog['formats']):
        raise ValueError("社区 CSV 发布清单无效")
    seen = set()
    for entry in catalog['formats']:
        if not isinstance(entry, dict) or set(entry) != {'id', 'revision', 'name', 'name_en', 'mapping_sha256'}:
            raise ValueError("社区 CSV 格式条目无效")
        key = entry['id']
        if (not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', key)
                or re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]', key) or key in seen
                or type(entry['revision']) is not int or not 0 < entry['revision'] < 2**31
                or any(not isinstance(entry[k], str) or not 1 <= len(entry[k]) <= 80
                       or not entry[k].isprintable() for k in ('name', 'name_en'))):
            raise ValueError("社区 CSV 格式标识、版本或名称无效")
        seen.add(key)
        raw = include(Path('connectors') / key / 'mapping.json')
        if len(raw) > 16384 or hashlib.sha256(raw).hexdigest() != entry['mapping_sha256']:
            raise ValueError("社区 CSV 映射大小或 SHA-256 不符")
        mapping = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
        if (not isinstance(mapping, dict) or mapping.get('id') != key
                or type(mapping.get('revision')) is not int or mapping['revision'] != entry['revision']):
            raise ValueError("社区 CSV 映射与清单不符")
    return payload


def _program(text, name):
    """Omit internal examples from comments and docstrings, retaining line numbers."""
    tree = ast.parse(text, filename=name)
    lines = text.splitlines(keepends=True)
    for token in tokenize.generate_tokens(StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            lines[row - 1] = lines[row - 1][:col].rstrip() + "\n"
    # CLI help is read as __doc__ by a few entry points.
    needs_help = any(isinstance(n, ast.Name) and n.id == "__doc__" for n in ast.walk(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.Module) and needs_help:
            continue
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(node, clean=False) is None:
            continue
        doc = node.body[0]
        start, end = doc.lineno - 1, doc.end_lineno - 1
        prefix = lines[start].encode()[:doc.col_offset].decode()
        suffix = lines[end].encode()[doc.end_col_offset:].decode()
        replacement = '""' if len(node.body) == 1 or suffix.strip() else ''
        lines[start:end + 1] = [prefix + replacement + suffix] + ['\n'] * (end - start)
    clean = ''.join(lines)
    compile(clean, name, 'exec')
    return clean


def _runtime_file(path):
    parts = path.parts
    if path.as_posix() == 'core/adapters/csv_trials.json':
        return True
    if parts[0] in ('core', 'importers'):
        return path.suffix == '.py' or path == IMPORTER_LICENSE
    if parts[:2] == ('vendor', 'china_bean_importers'):
        return (parts[2:] in [('LICENSE',), ('README.md',), ('pyproject.toml',)]
                or (parts[2:3] == ('china_bean_importers',) and path.suffix == '.py')
                or parts[2:] == ('china_bean_importers', 'thu_ecard', 'decode.js'))
    return False


def _web_files(root):
    static = Path('scripts/webstatic')
    index = static / 'app/index.html'
    yield index
    yield static / 'InterVariable.woff2'
    html = _source(root, index).read_text(encoding='utf-8')
    assets = index.parent / 'assets'
    for ext in ('js', 'css'):
        names = re.findall(r'/static/app/assets/(index-[\w-]{8}\.' + ext + r')"', html)
        if len(names) != 1:
            raise ValueError(f"前端入口缺少唯一的 {ext} 资源")
        yield assets / names[0]
        if ext == 'js':
            script = _source(root, assets / names[0]).read_text(encoding='utf-8')
            for name in sorted(set(re.findall(
                    r'/static/app/assets/((?:wechat-pay|za-bank|alipayhk|incake-mark)-[\w-]{8}\.(?:svg|jpg))', script))):
                yield assets / name


def copy_runtime(root, output, *, scripts, config, files):
    """Only tracked code and current frontend dependencies. Never traverse a data tree."""
    import yaml

    root, output = Path(root).resolve(), Path(output)
    if output.is_symlink() or (output.exists() and any(output.iterdir())):
        raise ValueError("发布副本需要空目录")
    tracked = _tracked(root, 'core', 'importers', 'scripts', 'vendor', 'config', *files)
    paths = {p for p in tracked if _runtime_file(p)}
    if Path('core/adapters/csv_trials.py') in paths:
        paths.add(Path('core/adapters/csv_trials.json'))
    paths.update(Path('scripts') / name for name in scripts)
    paths.update(Path('config') / name for name in config)
    paths.update(map(Path, files))
    paths.update((IMPORTER_LICENSE, Path('core/journal/loader.py'), Path('core/community_statements.py'),
                  Path('importers/ingestion.py')))
    if not paths <= tracked:
        raise ValueError(f"发布清单包含未纳入版本管理的文件：{sorted(paths - tracked)}")
    paths.update(_web_files(root))
    if any(p.is_relative_to(CONNECTORS) for p in paths):
        raise ValueError("社区 CSV 发布文件只能由清单指定")
    for path, raw in connector_payload(root).items():
        dest = output / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    for path in sorted(paths):
        source = _source(root, path)
        dest = output / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == '.py' and path.parts[0] != 'vendor' and path != Path('config/account_defaults.py'):
            dest.write_text(_program(source.read_text(encoding='utf-8'), str(path)), encoding='utf-8')
        else:
            dest.write_bytes(source.read_bytes())
    template = yaml.safe_load((output / 'config/policy-template.yaml').read_bytes())
    if (template.get('rules') or template.get('detail_mappings') or template.get('invest', {}).get('benchmark')
            or any(template['fair_value'].get(k) for k in ('unit_cost', 'snapshot'))):
        raise ValueError("政策模板含账本实例设置")
