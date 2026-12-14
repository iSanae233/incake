"""Build the frontend separately and compare the exact assets shipped by Flask."""
from filecmp import cmp
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "scripts/webstatic/app"


def files(directory):
    return {path.relative_to(directory) for path in directory.rglob("*") if path.is_file()}


def main():
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm is required to build the frontend")
    with tempfile.TemporaryDirectory() as directory:
        built = Path(directory)
        subprocess.run(
            [npm, "run", "build", "--", "--outDir", str(built)],
            cwd=ROOT / "web",
            check=True,
        )
        actual, expected = files(SHIPPED), files(built)
        changed = {p for p in actual & expected if not cmp(SHIPPED / p, built / p, shallow=False)}
        for message, paths in [
            ("Missing from the shipped frontend", expected - actual),
            ("Stale shipped file", actual - expected),
            ("Shipped bytes differ", changed),
        ]:
            for path in sorted(paths):
                print(f"{message}: {path}")
        return int(actual != expected or bool(changed))


if __name__ == "__main__":
    raise SystemExit(main())
