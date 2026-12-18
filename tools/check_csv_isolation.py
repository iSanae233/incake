"""Positive and negative checks with synthetic inputs only."""
from pathlib import Path
import errno
import os
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if sys.argv[1:2] == ["--bundle"]:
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


def require_denials(status):
    if status == 0:
        return
    if status < 0 or status >= 128 or status == 70:
        raise RuntimeError(f"fixture process failed ({status})")
    names = ("file read", "file write", "metadata", "keychain file",
             "loopback", "credential denial", "credential visible")
    failures = [name for bit, name in enumerate(names) if status & (1 << bit)]
    raise RuntimeError("failed isolation checks: " + ", ".join(failures))


def check_evidence(result, expected_size):
    # A broker that exits without a complete reply cannot pass the check.
    if result.returncode < 0 or result.returncode >= 128 or result.returncode == 70:
        require_denials(result.returncode)
    try:
        (stat_error, size, opened, permissions, flags, lookup, query,
         link_error, exists_error) = map(int, result.stdout.split())
    except ValueError:
        raise RuntimeError("incomplete isolation evidence") from None
    print(f"stat errno={stat_error} lstat={link_error} access={exists_error} size matches={size == expected_size} "
          f"keychain open={opened} status={permissions} flags={flags} lookup={lookup} SecItem={query} "
          f"failure mask={result.returncode}", flush=True)
    require_denials(result.returncode)
    if size != -1 or any(e not in (errno.EACCES, errno.EPERM) for e in (stat_error, link_error, exists_error)):
        raise RuntimeError("metadata denial unconfirmed")
    # errSecMissingEntitlement. Missing credentials and unavailable keychains
    # are insufficient evidence, even with a successful control lookup.
    if (opened not in (0, -34018) or flags or permissions not in (0, -34018)
            or lookup != -34018 or query != -34018):
        raise RuntimeError("keychain denial unconfirmed")


def check_denials():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise RuntimeError("Run fixture checks on a disposable GitHub runner")
    from uuid import uuid4
    import shutil
    name = "incake-qa-" + uuid4().hex
    d = Path("/private/tmp") / name
    d.mkdir(mode=0o700)
    try:
        probe = d / "control"
        source = Path(__file__).resolve().parents[1] / "packaging/csv_xpc.m"
        subprocess.run(["/usr/bin/xcrun", "clang", "-fobjc-arc", "-Wall", "-Werror",
                        "-DINCAKE_QA_CONTROL", "-framework", "Foundation", "-framework",
                        "Security", str(source), "-o", str(probe)], check=True, timeout=90)
        f = Path(d) / "synthetic.txt"
        contents = os.urandom(128 + int.from_bytes(os.urandom(2), "big"))
        f.write_bytes(contents)
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            # Only the child is confined. The parent owns and removes the fixture.
            bundle_args = ["--bundle", str(ROOT.parents[2])] if ROOT.name == "app" else []
            keychain = str(Path(d) / "fixture.keychain-db")

            def security(*args):
                subprocess.run(["/usr/bin/security", *args, keychain], check=True, timeout=10,
                               stdout=subprocess.DEVNULL)

            security("create-keychain", "-p", uuid4().hex)
            try:
                security("add-generic-password", "-s", name, "-a", name, "-w", "synthetic",
                         "-T", str(probe))
                if not Path(keychain).is_file():
                    raise RuntimeError("missing keychain file")
                def positive_control():
                    subprocess.run([str(probe), name], cwd="/", env={}, check=True, timeout=10)
                    control = subprocess.run(
                        [sys.executable, "-ISB", str(Path(__file__).resolve()), *bundle_args,
                         "control", name, keychain], cwd="/",
                        env={"RUNNER_ENVIRONMENT": os.environ["RUNNER_ENVIRONMENT"]}, stdout=subprocess.PIPE,
                        timeout=10, check=True)
                    if control.stdout != b"found" or f.read_bytes() != contents:
                        raise RuntimeError("missing positive control")

                positive_control()
                port = str(server.getsockname()[1])
                result = subprocess.run([*csv_service._command(), "--check-fixture", name, port],
                                        cwd="/", env={}, input=b"", stdout=subprocess.PIPE,
                                        timeout=15)
                positive_control()
                check_evidence(result, len(contents))
            finally:
                security("delete-keychain")
    finally:
        shutil.rmtree(d)


def control(name, keychain):
    import ctypes
    import re
    if (os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or not re.fullmatch("incake-qa-[0-9a-f]{32}", name)
            or Path(keychain) != Path("/private/tmp") / name / "fixture.keychain-db"
            or Path(keychain).resolve(strict=True) != Path(keychain)):
        raise RuntimeError("unexpected keychain control")
    name = name.encode()
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    find = security.SecKeychainFindGenericPassword
    find.restype = ctypes.c_int32
    find.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32,
                     ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    key = ctypes.c_void_p()
    item = ctypes.c_void_p()
    flags = ctypes.c_uint32()
    security.SecKeychainGetStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]

    def lookup():
        status = security.SecKeychainOpen(os.fsencode(keychain), ctypes.byref(key))
        if status or not key.value:
            return status, None
        if security.SecKeychainGetStatus(key, ctypes.byref(flags)) or not flags.value & 2:
            raise RuntimeError("synthetic keychain control lacks read permission")
        return status, find(key, len(name), name, len(name), name, None, None, ctypes.byref(item))

    if lookup() != (0, 0) or not item.value:
        raise RuntimeError("synthetic keychain control failed")
    os.write(1, b"found")


if __name__ == "__main__":
    if sys.platform == "linux" and sys.argv[1:] == ["--limits"]:
        check_limits()
        sys.exit(0)
    if sys.platform != "darwin":
        raise RuntimeError("Mac required")
    if len(sys.argv) == 4 and sys.argv[1] == "control":
        control(sys.argv[2], sys.argv[3])
    elif sys.argv[1:] == []:
        if not csv_trials.available():
            raise RuntimeError("isolated CSV trial failed")
        if len(csv_trials.directory()["formats"]) != 180:
            raise RuntimeError("unexpected catalog")
        check_limits()
        check_denials()
        print("Trial succeeded. File, network and credential checks passed.")
    else:
        raise ValueError("unexpected arguments")
