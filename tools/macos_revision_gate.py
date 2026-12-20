"""Append-only Beta 4.2 r1 verification. No upload, installation or tag mutation.

prepare runs on the networked host. Transfer its output and the reviewed
source to the guest. Pin lock.json independently; only check, executed in
the disposable guest, can write verified.json. Recheck the receipt on the
host with verify, and pass --downloads for a post-publication comparison.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.request import Request, build_opener
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import check_desktop_release as pair
import check_macos_native as native
import check_macos_release_matrix as matrix
import macos_release_gate as gate
from check_macos_upgrade import require
from verify_mcp_pair import PROTOCOL, SCOPES

VERSION = "0.1.0-beta.4.2"
REVISION = "r1"
TAG = "v" + VERSION
ORIGINAL_COMMIT = "e48cee40b0099fd55a942f1e9d89ae34feffee7f"
PUBLISHED_COMMIT = "e3c22b7c213f18feee22258f97822908ed24587d"
ORIGINAL_SHA256 = "a2ec8352272873c7c980b5a780f401f8fd8d1f6be09ce881e5ccc3d2e994dd55"
PUBLISHED_SHA256 = "b20146ebebbeb019d875b8060937065a9967fd3ed171774bb697f2c6779d2caa"
ORIGINAL_MCP_SHA256 = "30f0f2324cba28179dfc5c8c884d943055ad3369d161619b7786172b850e4efb"
ORIGINAL_MANIFEST = "5426e348170f535ef56f6bc0fa5c303cbcfdcd64a00a9c700ae09034f3fe6f06"
PUBLISHED_MANIFEST = "30518188dffaa8cec2a4913340d0bb87fea055da3ca5978c396a5f598034c815"
CONTROL_SHA256 = "d2d9c323f01990d4c753b8901e1f234af434366c793f799cd0b6af0f02d88cc9"
OLD = f"incake-{VERSION}"
PREFIX = f"{OLD}-{REVISION}"
APP = f"{PREFIX}-macos-arm64.zip"
MCP = f"{PREFIX}-mcp-macos-arm64.zip"
SOURCE = f"{PREFIX}-source.zip"
SUMS = f"{PREFIX}-SHA256SUMS"
OLD_APP = f"{OLD}-macos-arm64.zip"
OLD_MCP = f"{OLD}-mcp-macos-arm64.zip"
OLD_SOURCE = f"{OLD}-source.zip"
RELEASE_ID = 489236365
PRESERVED = {
    OLD_APP: (906941345, 46121667, PUBLISHED_SHA256),
    OLD_MCP: (906779553, 8663830, ORIGINAL_MCP_SHA256),
    OLD_SOURCE: (906941911, 4164542, "9bf1495c636909b51e377cf74a08505475d0706eaae4b0bdeb6b1ad882e5650e"),
    "MCP-SHA256SUMS": (906779379, 108, "6267d1dd9b096b26c5c1afd2e8961d553353b98fb3a6f50d635c5e3c858c0b95"),
    "SHA256SUMS": (906941874, 311, "707e5c7186578cddf56275c46d04bb9d32a24062d99e62a5800373d4f668ab60"),
}
EARLIER = {
    "0.1.0-beta.2": "be24d5387ea17d6b6edcb3dfc2c5909de103a6324c931e5afc0d7bf23c0106d7",
    "0.1.0-beta.3": "315a6ff79432e2407ca2b07ce682f82db7639c221c688a4514ad181d23c0d05d",
    "0.1.0-beta.4": "ec57f4e5d151224502b07b800ea3e17acc2f4db37e0632e8e385c4e903fbc0c4",
    "0.1.0-beta.4.1": "53968a88c4c89777e93e024926817d9110550a04c75a3181f286c7bd3db9425f",
}
CHECKS = ["sequential", "direct", "restart", "rollback"]
REVISION_CHECKS = ["original-to-revision", "revision-to-original",
                   "published-to-revision", "revision-to-published"]


def digest(path):
    require(path.is_file() and path.resolve() == path.absolute(), f"missing or redirected {path.name}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sha(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)


def catalog():
    result = {}
    for version, checksum in {**EARLIER, VERSION: PUBLISHED_SHA256}.items():
        name = f"incake-{version}-macos-arm64.zip"
        result[version] = dict(name=name, sha256=checksum,
                               url=f"{gate.RELEASES}/download/v{version}/{name}")
    return result


def tag_target():
    url = gate.API.split("/releases?")[0] + "/git/ref/tags/" + TAG
    request = Request(url, headers={"User-Agent": "incake-package-check"})
    with build_opener(gate._Direct()).open(request, timeout=30) as response:
        doc = json.loads(response.read(65536))
    require(doc["ref"] == "refs/tags/" + TAG and doc["object"]["type"] == "commit", "wrong ref")
    return doc["object"]["sha"]


def check_remote(extra=None, *, reader=None, tag_reader=tag_target):
    """All canonical history and IDs are pinned. No newer release or unknown attachment."""
    require(tag_reader() == ORIGINAL_COMMIT, "published tag moved")
    read = reader or gate._catalog_reader()
    current = []

    def previous(n):
        page = read(n)
        require(isinstance(page, list), "invalid release page")
        # A placeholder keeps the upstream pagination and strict version checks intact.
        result = []
        for row in page:
            if not row["draft"] and row["tag_name"] == TAG:
                current.append(row)
                result.append({"draft": True})
            else:
                result.append(row)
        return result

    history = gate.history(VERSION, previous)
    require(history == {v: catalog()[v] for v in EARLIER} and len(current) == 1, "history changed")
    release = current[0]
    require(release["id"] == RELEASE_ID and release["prerelease"] is True, "different release")
    assets = release["assets"]
    expected = {**PRESERVED, **(extra or {})}
    require(len(assets) == len(expected) and {a["name"] for a in assets} == set(expected)
            and len({a["id"] for a in assets}) == len(assets), "release attachment inventory changed")
    for item in assets:
        name = item["name"]
        asset_id, size, checksum = expected[name]
        require((asset_id is None or item["id"] == asset_id) and item["state"] == "uploaded"
                and item["size"] == size and item["digest"] == "sha256:" + checksum
                and item["browser_download_url"] == f"{gate.RELEASES}/download/{TAG}/{name}",
                f"changed asset {name}")


def check_source(path, commit):
    require(re.fullmatch("[0-9a-f]{40}", commit) and commit not in (ORIGINAL_COMMIT, PUBLISHED_COMMIT),
            "expected a distinct reviewed commit")
    prefix = OLD + "/"
    manifest = "packaging/mac-source-sha256.json"
    with ZipFile(path) as archive:
        require(archive.comment == commit.encode(), "wrong source commit")
        members = archive.infolist()
        require(len({i.filename for i in members}) == len(members), "duplicate source file")
        for item in members:
            require(item.filename.startswith(prefix) and ".." not in item.filename.split("/")
                    and "\\" not in item.filename and not stat.S_ISLNK(item.external_attr >> 16),
                    "unsafe source member")
        table = json.loads(archive.read(prefix + manifest))
        require({i.filename for i in members if not i.is_dir()} ==
                {prefix + p for p in [*table, manifest]}, "unlisted public source")
        for name, checksum in table.items():
            require(hashlib.sha256(archive.read(prefix + name)).hexdigest() == checksum,
                    f"source hash mismatch: {name}")
        for script in ("macos_revision_gate", "macos_release_gate", "check_macos_upgrade",
                       "check_macos_release_matrix", "check_macos_native", "check_desktop_release",
                       "verify_mcp_pair", "check_csv_isolation"):
            name = f"tools/{script}.py"
            require(digest(ROOT / name) == table[name], f"unmatched verification tool: {name}")


def frozen_files():
    return {**{"history/" + catalog()[v]["name"]: h for v, h in EARLIER.items()},
            "history/" + OLD_APP: ORIGINAL_SHA256, "control": CONTROL_SHA256,
            **{"published/" + n: h for n, (_, _, h) in PRESERVED.items()}}


def verify_lock(work, pin):
    path = work / "lock.json"
    require(sha(pin) and digest(path) == pin, "untrusted revision lock")
    lock = json.loads(path.read_bytes())
    files = lock["files"]
    frozen = frozen_files()
    require(lock["version"] == VERSION and lock["revision"] == REVISION and lock["history"] == catalog()
            and set(files) == set(frozen) | {APP, MCP, SOURCE}
            and all(files[k] == v for k, v in frozen.items()), "revision inputs changed")
    for name, expected in files.items():
        require(digest(work / name) == expected, f"checksum mismatch: {name}")
    require(files[APP] not in (ORIGINAL_SHA256, PUBLISHED_SHA256), "renamed old desktop")


    require(files[MCP] == ORIGINAL_MCP_SHA256, "changed same-version MCP")
    check_source(work / SOURCE, lock["source_commit"])
    return lock


def prepare(work, cache, published, assets, commit):
    check_remote()
    work.mkdir(mode=0o700)
    (work / "history").mkdir()
    (work / "published").mkdir()
    files = frozen_files()
    sources = {"history": cache, "published": published}
    for key, expected in files.items():
        path = sources[key.split("/")[0]] / Path(key).name if "/" in key else cache / key
        require(digest(path) == expected, f"unexpected cache bytes: {key}")
        shutil.copyfile(path, work / key)
    for name in (APP, MCP, SOURCE):
        files[name] = digest(assets / name)
        shutil.copyfile(assets / name, work / name)
    lock = dict(version=VERSION, revision=REVISION, history=catalog(), source_commit=commit, files=files)
    path = work / "lock.json"
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    pin = digest(path)
    verify_lock(work, pin)
    return pin


def guest():
    import pwd
    native.require_guest()
    user = pwd.getpwuid(os.getuid()).pw_name
    model = subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.model"], text=True, timeout=10).strip()
    require(user == "incakeqa" and re.fullmatch(r"VirtualMac\d+,\d+", model),
            "r1 requires a dedicated local Apple VM")
    return dict(user=user, model=model, architecture=platform.machine())


def isolation(app, work, scratch):
    # The offline guest must not need Xcode or the host's keychain.
    tools = scratch / "tools"
    tools.mkdir()
    shutil.copyfile(ROOT / "tools/check_csv_isolation.py", tools / "check_csv_isolation.py")
    shutil.copyfile(work / "control", scratch / "control")
    require(digest(scratch / "control") == CONTROL_SHA256, "wrong isolation control")
    script = """
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd() / 'tools'))
import check_csv_isolation as probe
probe.check_denials(prebuilt=Path.cwd() / 'control')
if not probe.csv_trials.available() or len(probe.csv_trials.directory()['formats']) != 180:
    raise RuntimeError('CSV catalog unavailable')
probe.check_limits()
"""
    subprocess.run([app / "Contents/Resources" / gate.upgrade.PYTHON, "-ISB", "-c", script,
                    "--bundle", app], cwd=scratch, timeout=150, check=True)


def validate_pair(result):
    require(result["ok"] is True and result["app_version"] == VERSION
            and result["sdk_sha256"] == pair.SDK_TREE and result["protocol"] == PROTOCOL
            and result["sha256"] == ORIGINAL_MCP_SHA256, "wrong companion or SDK")
    for field in ("checks", "entry_checks"):
        rows = result[field]
        require(len(rows) == len(SCOPES) and {r["access"] for r in rows} == set(SCOPES),
                "missing MCP scope")
        for row in rows:
            require(row["tools"] == len(SCOPES[row["access"]]) and row["formal"]
                    and row["cash_summary"] == "ok"
                    and (field == "entry_checks" or row["stale_connection"] == "installation_changed"),
                    "incomplete MCP evidence")


def validate_receipt(report):
    """Validate trusted, independently SHA-pinned evidence; a JSON file is not attestation."""
    require(report["version"] == VERSION and report["revision"] == REVISION
            and report["original_commit"] == ORIGINAL_COMMIT and report["published_commit"] == PUBLISHED_COMMIT
            and report["history"] == catalog() and report["original_sha256"] == ORIGINAL_SHA256
            and report["published_sha256"] == PUBLISHED_SHA256
            and report["original_manifest_sha256"] == ORIGINAL_MANIFEST
            and report["published_manifest_sha256"] == PUBLISHED_MANIFEST,
            "original identity mismatch")
    require(re.fullmatch("[0-9a-f]{40}", report["source_commit"])
            and report["source_commit"] not in (ORIGINAL_COMMIT, PUBLISHED_COMMIT)
            and all(sha(report[key]) for key in ("source_sha256", "sha256", "app_manifest_sha256", "lock_sha256"))
            and report["sha256"] not in (ORIGINAL_SHA256, PUBLISHED_SHA256)
            and report["app_manifest_sha256"] not in (ORIGINAL_MANIFEST, PUBLISHED_MANIFEST),
            "revision identity mismatch")
    require(report["checks"] == CHECKS and report["revision_checks"] == REVISION_CHECKS
            and report["native"] is True and report["csv_isolation"] is True
            and report["vm"]["user"] == "incakeqa" and report["vm"]["architecture"] == "arm64"
            and re.fullmatch(r"VirtualMac\d+,\d+", report["vm"]["model"]), "incomplete guest checks")
    validate_pair(report["mcp"])
    return report


def unpack(path, destination, version):

    with ZipFile(path) as archive:
        members = archive.infolist()
        require(members and len({f.filename.casefold() for f in members}) == len(members),
                "duplicate application member")
        for entry in members:
            name = entry.filename
            require(name.startswith("incake.app/") and "\\" not in name
                    and not any(v in ("", ".", "..") for v in name.rstrip("/").split("/")),
                    "unsafe application member")
            if stat.S_ISLNK(entry.external_attr >> 16):
                require(name in {"incake.app/Contents/Resources/runtime/bin/python",
                                 "incake.app/Contents/Resources/runtime/bin/python3"}
                        and archive.read(entry) == b"python3.12", "unexpected application link")
    return gate.unpack(path, destination, version)


def check(work, pin, out, full):
    lock = verify_lock(work, pin)
    require(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon required")
    vm = guest() if full else None
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=out, suffix=".noindex") as temp:
        scratch = Path(temp).resolve()
        previous = [unpack(work / "history" / catalog()[v]["name"], scratch / v, v) for v in EARLIER]
        original = unpack(work / "history" / OLD_APP, scratch / "original", VERSION)
        published = unpack(work / "published" / OLD_APP, scratch / "published", VERSION)
        candidate = unpack(work / APP, scratch / "revision", VERSION)
        builds = [*previous, original, published]
        fingerprints = {app: gate.upgrade.app_fingerprint(app) for app in [*builds, candidate]}
        require(fingerprints[original] == ORIGINAL_MANIFEST and fingerprints[published] == PUBLISHED_MANIFEST,
                "wrong unpacked original")
        require(fingerprints[candidate] not in (ORIGINAL_MANIFEST, PUBLISHED_MANIFEST),
                "repackaged old application")
        contract = candidate / "Contents/Resources/mcp-compatibility.json"
        require(contract.is_file() and not contract.is_symlink(), "missing new MCP contract")
        # Feed the unmodified canonical pair verifier a byte-identical temporary sibling.
        sibling = scratch / OLD_MCP
        shutil.copyfile(work / MCP, sibling)
        require(digest(sibling) == lock["files"][MCP], "MCP staging mismatch")
        result = pair.check_pair(candidate, VERSION, sibling)
        require(result["sha256"] == lock["files"][MCP], "MCP verification mismatch")
        validate_pair(result)
        matrix.revision_matrix(previous, [original, published], candidate, VERSION, fingerprints)
        for prior in (original, published):
            gate.upgrade.revision_roundtrip(prior, candidate, VERSION,
                                            {p: fingerprints[p] for p in (prior, candidate)})
        if full:
            native.verify(builds, candidate)
            isolation(candidate, work, scratch)
        for app, expected in fingerprints.items():
            gate.upgrade.verify_app(app, gate.upgrade.app_version(app))
            require(gate.upgrade.app_fingerprint(app) == expected, "tested application changed")
        require(verify_lock(work, pin) == lock, "inputs changed during verification")
        report = dict(version=VERSION, revision=REVISION, original_commit=ORIGINAL_COMMIT,
                      published_commit=PUBLISHED_COMMIT, source_commit=lock["source_commit"],
                      source_sha256=lock["files"][SOURCE], lock_sha256=pin, history=lock["history"],
                      original_sha256=ORIGINAL_SHA256, published_sha256=PUBLISHED_SHA256,
                      original_manifest_sha256=fingerprints[original], published_manifest_sha256=fingerprints[published],
                      app_manifest_sha256=fingerprints[candidate], sha256=lock["files"][APP], mcp=result,
                      native=full, vm=vm, csv_isolation=full, checks=CHECKS, revision_checks=REVISION_CHECKS)
        if full:
            validate_receipt(report)
    file = out / ("verified.json" if full else "partial.json")
    with file.open("x") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    return digest(file)


def verify(work, pin, receipt, receipt_sha, downloads=None):
    lock = verify_lock(work, pin)
    require(digest(receipt) == receipt_sha, "untrusted verification receipt")
    report = validate_receipt(json.loads(receipt.read_bytes()))
    files = lock["files"]
    require(report["lock_sha256"] == pin and report["source_commit"] == lock["source_commit"]
            and report["sha256"] == files[APP] and report["mcp"]["sha256"] == files[MCP]
            and report["source_sha256"] == files[SOURCE], "different artifacts tested")
    extra = {}
    lines = [f"{files[name]}  {name}" for name in (APP, MCP, SOURCE)]
    if downloads:
        checksums = downloads / SUMS
        for name in (APP, MCP, SOURCE, SUMS):
            path = downloads / name
            actual = digest(path)
            if name != SUMS:
                require(actual == files[name], f"download mismatch: {name}")
            extra[name] = None, path.stat().st_size, actual
        require(checksums.read_text() == "\n".join(lines) + "\n", "wrong revision checksum file")
    check_remote(extra)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("prepare", "check", "headless", "verify"):
        command = modes.add_parser(mode)
        command.add_argument("work", type=Path)
        if mode == "prepare":
            for option in ("cache", "published", "assets"):
                command.add_argument("--" + option, required=True, type=Path)
            command.add_argument("--commit", required=True)
        else:
            command.add_argument("--lock-sha256", required=True)
            if mode == "verify":
                command.add_argument("--receipt", type=Path, required=True)
                command.add_argument("--receipt-sha256", required=True)
                command.add_argument("--downloads", type=Path)
            else:
                command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "prepare":
        print(prepare(args.work, args.cache, args.published, args.assets, args.commit))
    elif args.mode == "verify":
        print(verify(args.work, args.lock_sha256, args.receipt, args.receipt_sha256, args.downloads))
    else:
        print(check(args.work, args.lock_sha256, args.out, args.mode == "check"))


if __name__ == "__main__":
    main()
