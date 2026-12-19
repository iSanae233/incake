"""Resolve all published Mac builds, verify exact ZIPs and test before approving a candidate."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import Request, build_opener, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from core.composition.app_updates import API, RELEASES, _Direct, fetch, version_key
import check_macos_upgrade as upgrade
from check_macos_upgrade import require
from check_macos_release_matrix import matrix


def _catalog_reader():
    token = os.environ.pop("INCAKE_RELEASES_TOKEN", "")
    if not token:
        return fetch

    def page(number):
        request = Request(f"{API}&page={number}", headers={
            "Accept": "application/vnd.github+json", "User-Agent": "incake-package-check"})
        request.add_unredirected_header("Authorization", "Bearer " + token)
        with build_opener(_Direct()).open(request, timeout=30) as response:
            raw = response.read(4_000_001)
        require(len(raw) <= 4_000_000, "oversized release list")
        return json.loads(raw)
    return page


def history(candidate, source=None):
    if source is None:
        source = _catalog_reader()
    limit = version_key(candidate)
    require(limit, "invalid target version")
    catalog = {}
    for page in range(1, 101):
        rows = source(page)
        require(isinstance(rows, list), "invalid release list")
        for row in rows:
            if row["draft"]:
                continue
            tag = row["tag_name"]
            version = tag.removeprefix("v")
            key = version_key(version)
            require(key and tag == "v" + version and key < limit and version not in catalog,
                    "unrecognized release or target is not newer")
            name = f"incake-{version}-macos-arm64.zip"
            assets = [item for item in row["assets"] if item["name"] == name and item["state"] == "uploaded"]
            require(len(assets) == 1, "published Mac archive missing")
            asset = assets[0]
            digest = asset.get("digest") or ""
            require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "unverified Mac asset")
            url = f"{RELEASES}/download/{tag}/{name}"
            require(asset["browser_download_url"] == url, "unexpected release URL")
            catalog[version] = dict(name=name, url=url, sha256=digest[7:])
        if len(rows) < 100:
            break
    else:
        raise RuntimeError("history truncated")
    require(catalog, "no historical packages")
    return {v: catalog[v] for v in sorted(catalog, key=version_key)}


def digest(path):
    with path.open("rb") as file:
        return sha256(file.read()).hexdigest()


def unpack(path, target, version):
    with ZipFile(path) as archive:
        for member in archive.namelist():
            require(member.startswith("incake.app/") and ".." not in Path(member).parts, "unexpected ZIP member")
    target.mkdir()
    subprocess.run(["/usr/bin/ditto", "-x", "-k", str(path), str(target)], check=True, timeout=180)
    app = target / "incake.app"
    upgrade.verify_app(app, version)
    return app


def prepare(candidate, work, cache=None):
    catalog = history(candidate)
    work.mkdir(mode=0o700)
    for version, info in catalog.items():
        path = (cache or work) / info["name"]
        if cache is None:
            request = Request(info["url"], headers={"User-Agent": "incake-package-check"})
            with urlopen(request, timeout=90) as response, path.open("xb") as output:
                while block := response.read(1024*1024):
                    output.write(block)
        require(digest(path) == info["sha256"], "historical ZIP checksum mismatch")
        unpack(path, work / version, version)
    (work / "history.json").write_text(json.dumps(catalog, indent=2))
    print(work / next(reversed(catalog)) / "incake.app/Contents/Resources/runtime")


def check(candidate, work, package, native):
    catalog = history(candidate)
    require(json.loads((work / "history.json").read_bytes()) == catalog, "release history changed")
    require(package.name == f"incake-{candidate}-macos-arm64.zip", "wrong package")
    import check_desktop_release as paired
    companion = paired.pair_path(package, candidate)
    require(companion.is_file() and not companion.is_symlink(), "matching MCP ZIP is mandatory")
    initial = digest(package)
    initial_mcp = digest(companion)
    builds = []
    for version in catalog:
        app = work / version / "incake.app"
        upgrade.verify_app(app, version)
        builds.append(app)
    target = unpack(package, work / "candidate", candidate)
    pair_report = paired.check_pair(target, candidate, companion)
    require(initial_mcp == pair_report["sha256"], "MCP ZIP changed before checks")
    matrix([*builds, target])
    upgrade.exercise(builds[-1], target)
    if native:
        from check_macos_native import verify
        verify(builds, target)
    require(digest(package) == initial, "candidate ZIP changed during checks")
    require(digest(companion) == initial_mcp, "MCP ZIP changed during checks")
    report = dict(version=candidate, sha256=initial, mcp=pair_report, history=catalog, native=native,
                  checks=["sequential", "direct", "restart", "rollback"])
    (work / ("verified.json" if native else "partial.json")).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "check", "headless"))
    parser.add_argument("version")
    parser.add_argument("work", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    if args.mode == "prepare":
        prepare(args.version, work, args.cache)
    else:
        require(args.package is not None, "missing candidate ZIP")
        check(args.version, work, args.package.resolve(), args.mode == "check")
