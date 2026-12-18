"""Positive and negative checks with synthetic inputs only."""
from pathlib import Path
import os
import platform
import re
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = sys.argv[1:2] == ["--bundle"]
if BUNDLED:
    ROOT = Path(sys.argv[2]).resolve() / "Contents/Resources/app"
    del sys.argv[1:3]
sys.path.insert(0, str(ROOT))

from core.adapters import csv_service, csv_trials, csv_worker


if Path(csv_worker.__file__).resolve() != ROOT / "core/adapters/csv_worker.py":
    raise RuntimeError("unexpected worker")


def check_limits():
    from core.adapters.csv_service import Manual
    import time

    header = b"Date,Description,Amount\n"
    prefix, suffix = b"2026-02-17,", b",-1.00\n"
    size, count = 4 * 1024**2, 50_000
    width, extra = divmod(size - len(header), count)
    field = b"x" * (width - len(prefix) - len(suffix))
    data = header + (prefix + field + b"x" + suffix) * extra + (prefix + field + suffix) * (count - extra)
    assert len(data) == size
    start = time.monotonic()
    facts = Manual.parse(data, currency="EUR", product="deposit")
    assert facts["record_count"] == count
    assert all(row["row"] == k and row["account_delta"] == "-1.00"
               for k, row in enumerate(facts["transactions"], start=2))
    print(f"Verified {count} rows at {size} bytes in {time.monotonic() - start:.2f}s", flush=True)


def check_evidence(result):
    try:
        read, write, network, native_stat, blocked = map(int, result.stdout.split())
    except ValueError:
        raise RuntimeError("incomplete isolation evidence") from None
    print(f"native read/write/network denials={read}/{write}/{network} native stat visible={native_stat} "
          f"Wasm imports blocked={blocked}/10 exit={result.returncode}", flush=True)
    if (result.returncode or (read, write, network) != (1, 1, 1)
            or native_stat not in (0, 1) or blocked != 10):
        raise RuntimeError("Wasm boundary unconfirmed")
    return bool(native_stat)


def disposable_guest():
    if sys.platform != "darwin" or platform.machine() != "arm64" or os.getuid() == 0:
        return False
    import pwd
    account = pwd.getpwuid(os.getuid())
    if account.pw_name != "incakeqa":
        return False
    model = subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.model"],
                                    env={}, text=True, timeout=5).strip()
    return bool(re.fullmatch(r"VirtualMac[0-9]+,[0-9]+", model))


def require_disposable():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" and not disposable_guest():
        raise RuntimeError("Requires a disposable hosted runner or the dedicated Apple VM test account")


def check_denials(*, prebuilt=None):
    require_disposable()
    from uuid import uuid4
    import shutil
    name = "incake-qa-" + uuid4().hex
    d = Path("/private/tmp") / name
    d.mkdir(mode=0o700)
    try:
        probe = d / "control"
        if prebuilt is None:
            source = Path(__file__).resolve().parents[1] / "packaging/csv_xpc.m"
            subprocess.run(["/usr/bin/xcrun", "clang", "-fobjc-arc", "-Wall", "-Werror",
                            "-DINCAKE_QA_CONTROL", "-framework", "Foundation", "-framework",
                            "Security", str(source), "-o", str(probe)], check=True, timeout=90)
        else:
            if not disposable_guest() or prebuilt != Path(__file__).resolve().parents[1] / "control" or prebuilt.resolve() != prebuilt:
                raise RuntimeError("unexpected control binary")
            shutil.copyfile(prebuilt, probe)
            probe.chmod(0o700)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(probe)], check=True, timeout=15)
        # The credential itself lives in the disposable account's default keychain.
        f = d / "synthetic.txt"
        contents = os.urandom(128 + int.from_bytes(os.urandom(2), "big"))
        f.write_bytes(contents)
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            port = str(server.getsockname()[1])
            command = [*csv_service._command(), "--check-fixture", name, port]
            import select
            with subprocess.Popen([str(probe), name], cwd="/", env={}, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE) as control:
                try:
                    if not select.select([control.stdout], [], [], 12)[0] or control.stdout.readline() != b"ready\n":
                        raise RuntimeError("initial QA decryption failed")
                    result = subprocess.run(command, cwd="/", env={}, input=b"",
                                            stdout=subprocess.PIPE, timeout=15)
                    control.communicate(input=b"1", timeout=12)
                    check_evidence(result)
                    if control.returncode or f.read_bytes() != contents:
                        raise RuntimeError("final QA decryption, cleanup or file check failed")
                finally:
                    if control.poll() is None:
                        control.stdin.close()
                        try:
                            control.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            control.kill()
                            raise
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    if sys.platform == "linux" and sys.argv[1:] == ["--limits"]:
        check_limits()
        sys.exit(0)
    if sys.platform != "darwin":
        raise RuntimeError("Mac required")
    if sys.argv[1:] == []:
        check_denials()
        if not csv_trials.available():
            raise RuntimeError("isolated CSV trial failed")
        if len(csv_trials.directory()["formats"]) != 180:
            raise RuntimeError("unexpected catalog")
        check_limits()
        print("Trial and Wasm isolation checks passed. Native metadata reported separately.")
    else:
        raise ValueError("unexpected arguments")
