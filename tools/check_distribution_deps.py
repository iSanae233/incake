"""Read-only dependency gate. Run with Python 3.12, optionally --site-packages DIR.

Inspect source and declarations, never import the application or discover the
host's distributions. DIR should be a dedicated, unpacked runtime installation.
"""
import argparse
import ast
from email.parser import BytesHeaderParser
from pathlib import Path
import re
import sys
import tomllib


ROOT = Path(__file__).resolve().parents[1]
# Independent of packaging/public_files.py: do not execute the code being checked.
FORBIDDEN = frozenset({
    "beancount", "beangulp", "beanprice", "beanquery", "fava", "tariochbctools",
    "fitz", "pymupdf", "pymupdfb", "camelot", "camelot-py",
})
SOURCE_DIRS = {"core", "incake_connectors", "importers", "scripts", "vendor", "packaging", "tools"}
SKIP = {"config", "tests", "test", "fixtures", "__pycache__", "site-packages",
        "venv", "node_modules", "webstatic", "build", "dist"}


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_name(spec):
    # The name precedes extras, markers, versions and PEP 508 direct references.
    spec = re.split(r"\s+#", spec.strip(), maxsplit=1)[0]
    match = re.match(r"([a-zA-Z0-9][\w.-]*)(?=[\s\[<>=!~;@(]|$)", spec)
    if not match:
        match = re.search(r"[#&]egg=([\w.-]+)", spec)
    return canonical(match[1]) if match else None


def strings(node):
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        for item in node.elts:
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                yield item.value


class Imports(ast.NodeVisitor):
    """Recognize actual dependency uses, not comments, aliases or rejection lists."""
    def __init__(self):
        self.aliases = {}
        self.loops = {}
        self.hits = set()

    def check(self, node, name, kind="import"):
        key = canonical(name.partition(".")[0]) if kind == "import" else requirement_name(name)
        if key in FORBIDDEN:
            self.hits.add((node.lineno, kind, key))

    def visit_Import(self, node):
        for item in node.names:
            self.check(node, item.name)
            if item.asname:
                self.aliases[item.asname] = item.name

    def visit_ImportFrom(self, node):
        if not node.level and node.module:
            self.check(node, node.module)
            for item in node.names:
                self.aliases[item.asname or item.name] = f"{node.module}.{item.name}"

    def visit_For(self, node):
        # Runtime fingerprinting queries distribution(name) over a literal tuple.
        previous = self.loops.copy()
        if isinstance(node.target, ast.Name):
            self.loops[node.target.id] = tuple(strings(node.iter))
        self.generic_visit(node)
        self.loops = previous

    def visit_Call(self, node):
        arg = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg in {"name", "distribution_name", "mod_name"}), None)
        if arg is not None and isinstance(node.func, (ast.Name, ast.Attribute)):
            head, dot, rest = ast.unparse(node.func).partition(".")
            func = self.aliases.get(head, head) + dot + rest
            values = self.loops.get(arg.id, ()) if isinstance(arg, ast.Name) else ()
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                values = (arg.value,)
            for value in values:
                if func in {"__import__", "builtins.__import__", "importlib.import_module", "runpy.run_module"}:
                    self.check(node, value)
                elif func in {"importlib.metadata.version", "importlib.metadata.distribution",
                              "importlib.metadata.metadata", "importlib.metadata.requires"}:
                    self.check(node, value, "metadata")
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in {"hiddenimports", "DESKTOP_DEPS"}:
                for value in strings(node.value):
                    self.check(node, value, "import" if target.id == "hiddenimports" else "dependency")
        self.generic_visit(node)


def sources(directory):
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.name in SKIP or path.name == "config.example.py":
            continue
        if path.is_symlink():
            raise ValueError(f"refusing source link: {path}")
        if path.is_dir():
            yield from sources(path)
        elif path.suffix in {".py", ".spec"} or path.name == "pyproject.toml":
            yield path


def pyproject(text):
    data = tomllib.loads(text)
    project = data.get("project", {})
    if "dependencies" in project.get("dynamic", []):
        raise ValueError("dynamic project dependencies cannot be audited statically")
    yield "project.name", project.get("name", "")
    for dep in project.get("dependencies", []):
        yield "project.dependencies", dep
    for group, deps in project.get("optional-dependencies", {}).items():
        for dep in deps:
            yield f"project.optional-dependencies.{group}", dep
    for dep in data.get("build-system", {}).get("requires", []):
        yield "build-system.requires", dep


def requirements(text, manifests):
    # Never follow arbitrary -r/-c paths (including URLs). All root requirements
    # files are audited once, even if included more than once or conditionally.
    for line, raw in enumerate(text.replace("\\\n", "").splitlines(), 1):
        spec = raw.strip()
        if not spec or spec.startswith("#"):
            continue
        include = re.match(r"(?:-[rc]|--(?:requirement|constraint)[= ])\s*(\S+)", spec)
        if include:
            if include[1].removeprefix("./") not in manifests:
                raise ValueError(f"line {line}: include outside audited requirements")
            continue
        if spec.startswith("--") and not spec.startswith("--editable"):
            continue
        if spec.replace("\\", "/").removeprefix("-e ") == "./vendor/china_bean_importers":
            continue  # pyproject.toml is audited independently
        if not requirement_name(spec):
            raise ValueError(f"line {line}: unnamed requirement; use a PEP 508 named reference")
        yield line, spec


def project_findings(root):
    manifests = {p.name for p in root.glob("requirements*") if p.suffix in {".txt", ".in"}}
    manifests.add("requirements.txt")
    files = [root / name for name in sorted(manifests)] + sorted(root.glob("*.py"))
    for folder in sorted(SOURCE_DIRS):
        base = root / folder
        if base.is_symlink():
            raise ValueError(f"refusing source link: {folder}")
        if base.is_dir():
            files.extend(sources(base))
    for path in files:
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or linked source: {rel}")
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix in {".py", ".spec"}:
            visitor = Imports()
            visitor.visit(ast.parse(text, filename=rel))
            for line, kind, key in sorted(visitor.hits):
                yield f"{rel}:{line}: {kind} {key}"
        else:
            deps = pyproject(text) if path.suffix == ".toml" else requirements(text, manifests)
            try:
                for field, spec in deps:
                    key = requirement_name(spec)
                    if key in FORBIDDEN:
                        yield f"{rel}:{field}: dependency {key}"
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"{rel}: {exc}") from exc


def strong_license(headers):
    # Avoid matching LGPL, prose in a license body, or a permissive alternative.
    fields = [headers.get("License-Expression") or headers.get("License", "")]
    if not headers.get("License-Expression"):
        fields.extend(c for c in headers.get_all("Classifier", []) if c.startswith("License ::"))
    for field in fields:
        first = str(field).split("\n", 1)[0]
        if all(re.search(r"\b(?:A?GPL(?:v?\d+)?\b|GNU (?:Affero )?General Public License\b)",
                         option, re.I) for option in re.split(r"\s+OR\s+(?!later)", first, flags=re.I)):
            return True
    return False


def installed_findings(site):
    if site.is_symlink() or not site.is_dir():
        raise ValueError(f"not a dedicated site-packages directory: {site}")
    count = 0
    for info in sorted(site.iterdir()):
        if info.suffix not in {".dist-info", ".egg-info"}:
            continue
        if info.is_symlink():
            raise ValueError(f"refusing metadata link: {info.name}")
        path = info / "METADATA" if info.suffix == ".dist-info" else info
        if info.suffix == ".egg-info" and info.is_dir():
            path = info / "PKG-INFO"
        rel = path.relative_to(site).as_posix()
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or linked metadata: {rel}")
        with path.open("rb") as stream:
            headers = BytesHeaderParser().parse(stream)
        names = headers.get_all("Name", [])
        if len(names) != 1 or not re.fullmatch(r"[\w.-]+", names[0]):
            raise ValueError(f"invalid distribution name: {rel}")
        name = canonical(names[0])
        count += 1
        if name in FORBIDDEN:
            yield f"{rel}: installed {name}"
        elif strong_license(headers):
            yield f"{rel}: GPL/AGPL license: {name}"
        for dep in headers.get_all("Requires-Dist", []):
            key = requirement_name(dep)
            # An unselected extra isn't a dependency of the delivered runtime.
            if key in FORBIDDEN and not re.search(r";.*\bextra\b", dep):
                yield f"{rel}: Requires-Dist {key}"
    if not count:
        raise ValueError("no distribution metadata in supplied site-packages")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=ROOT)
    cli.add_argument("--site-packages", type=Path, help="explicit staged installation only")
    args = cli.parse_args(argv)
    try:
        findings = list(project_findings(args.root))
        if args.site_packages is not None:
            findings.extend(installed_findings(args.site_packages))
    except (OSError, SyntaxError, ValueError) as exc:
        print(f"Incomplete dependency audit: {exc}", file=sys.stderr)
        return 2
    if findings:
        print("\n".join(findings), file=sys.stderr)
        return 1
    scope = "project + staged metadata" if args.site_packages else "project only"
    print(f"Distribution dependency check passed ({scope})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
