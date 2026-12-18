"""Prepare the isolated, source-only macOS test harness. Never used by the installed app."""
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "packaging"), str(ROOT)]
import mac_xpc
from core.adapters import csv_service


def prepare(*, lab=False):
    if sys.platform != "darwin" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Requires macOS with CPython 3.12")
    output = ROOT / "build/incake-csv-test"
    if output.resolve() != output:
        raise RuntimeError("Unsafe fixture location")
    output.mkdir(parents=True, exist_ok=False)
    try:
        resources = output / "Contents/Resources"
        base = Path(sys.base_prefix)
        runtime = resources / "runtime"
        lib = runtime / "lib"
        lib.mkdir(parents=True)
        src = base / "lib/libpython3.12.dylib"
        if not src.is_file():
            src = base / "Python"
        shutil.copyfile(src, lib / "libpython3.12.dylib")
        shutil.copytree(base / "lib/python3.12", lib / "python3.12",
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "test", "tests", "idlelib"))
        for name in csv_service.COMPONENTS:
            target = resources / "app" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        exe = mac_xpc.build(resources.parent, "0.1.0-beta.4.1", lab=lab)
        if exe != csv_service._broker():
            raise RuntimeError("Unexpected test executable")
    except BaseException:
        shutil.rmtree(output)
        raise


if __name__ == "__main__":
    prepare(lab=True)
