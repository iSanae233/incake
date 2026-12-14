"""Produce the same reviewed connector bytes as a ZIP and an optional public tree."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from public_files import CONNECTORS, connector_payload, _source, _tracked

ROOT = Path(__file__).resolve().parents[1]
# Update only after manual privacy and rights review of all changed bytes.
REVIEWED_MANIFEST = "004920402f23432ed0ceb53ff403235d9e4eda4d88c2cff4e21fb4c7628ccde9"


def selected_files(root):
    tracked = _tracked(root, str(CONNECTORS))
    index = CONNECTORS / "RELEASE.json"
    if index not in tracked:
        raise ValueError("Missing tracked release manifest")
    raw = _source(root, index).read_bytes()
    if sha256(raw).hexdigest() != REVIEWED_MANIFEST:
        raise ValueError("Unreviewed release manifest")
    files = {index: raw}
    for item, digest in json.loads(raw)["sha256"].items():
        rel = CONNECTORS / item
        if rel not in tracked:
            raise ValueError(f"Untracked file: {rel}")
        data = _source(root, rel).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Unreviewed bytes: {rel}")
        files[rel] = data
    # The app must consume precisely the reviewed reader and mapping bytes.
    if not connector_payload(root).items() <= files.items():
        raise ValueError("Application and standalone connector bytes differ")
    return files


def write_tree(directory, files):
    directory.mkdir()
    try:
        for rel, data in files.items():
            target = directory / rel.relative_to(CONNECTORS)
            target.parent.mkdir(exist_ok=True, parents=True)
            with target.open("xb") as out:
                out.write(data)
    except BaseException:
        shutil.rmtree(directory)
        raise


def export(path, tree=None):
    files = selected_files(ROOT)
    with TemporaryDirectory() as temp:
        directory = Path(temp) / CONNECTORS
        write_tree(directory, files)
        for args in (("review.py", "release"), ("verify.py",), ("test_review.py",),
                     ("test_layout.py",), ("test_convert.py",),
                     ("test_manual_csv.py",), ("test_institutions.py",)):
            subprocess.run([sys.executable, "-ISB", *args], cwd=directory, check=True)
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        for rel in sorted(files):
            info = ZipInfo(rel.as_posix())
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, files[rel], compress_type=ZIP_DEFLATED)
    payload = data.getvalue()
    with path.open("xb") as out:
        try:
            out.write(payload)
            out.flush()
            if tree is not None:
                write_tree(tree, files)
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    return sha256(payload).hexdigest()


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--output', type=Path, required=True)
    args.add_argument('--tree', type=Path, help="New public tree directory, without the ZIP wrapper")
    options = args.parse_args()
    print(export(options.output, options.tree))
