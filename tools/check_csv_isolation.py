"""Positive and negative checks with synthetic inputs only."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.adapters import csv_trials, csv_worker


def check_denials():
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "synthetic.txt"
        f.write_text("synthetic")
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            # Only the child is confined. The parent owns and removes the fixture.
            reply = subprocess.run([sys.executable, "-ISB", __file__, "child", str(f),
                                    str(server.getsockname()[1])], cwd="/", env={},
                                   stdout=subprocess.PIPE, timeout=10, check=True)
            if reply.stdout != b"denied":
                raise RuntimeError("missing isolation evidence")


def child(filename, port):
    # Preload libraries and resolve the credential query before entering confinement.
    import ctypes
    from uuid import uuid4
    name = ("incake-qa-" + uuid4().hex).encode()
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    find = security.SecKeychainFindGenericPassword
    find.restype = ctypes.c_int32
    find.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32,
                     ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    csv_worker.lockdown()
    for attempt in (lambda: os.open(filename, os.O_RDONLY), lambda: os.open(filename, os.O_WRONLY),
                    lambda: os.stat(filename), lambda: socket.socket().connect(("127.0.0.1", port))):
        try:
            attempt()
        except PermissionError:
            continue
        raise RuntimeError("unexpected access")
    # The random service and account identify no real item. A normal not-found
    # reply would indicate that the credential service was reachable.
    status = find(None, len(name), name, len(name), name, None, None, None)
    if status not in (-25291, -34018):
        raise RuntimeError("credential access denial not established: " + str(status))
    os.write(1, b"denied")
    os._exit(0)


if __name__ == "__main__":
    if sys.platform != "darwin":
        raise RuntimeError("Mac required")
    if sys.argv[1:] and sys.argv[1] == "child":
        child(sys.argv[2], int(sys.argv[3]))
    elif sys.argv[1:] == []:
        if not csv_trials.available():
            raise RuntimeError("isolated CSV trial failed")
        if len(csv_trials.directory()["formats"]) != 180:
            raise RuntimeError("unexpected catalog")
        check_denials()
        print("Trial succeeded. File, network and credential checks passed.")
    else:
        raise ValueError("unexpected arguments")
