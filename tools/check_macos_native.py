"""Native desktop and synthetic login-keychain checks for a disposable macOS user only."""
import json
import os
from pathlib import Path
import platform
import pwd
import re
import runpy
import subprocess
import sys
import tempfile
import time
from uuid import uuid4


def require_guest():
    if sys.platform == "darwin" and platform.machine() == "arm64" and os.getuid() != 0:
        user = pwd.getpwuid(os.getuid()).pw_name
        if user == "incakeqa" and subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "hw.model"], text=True).startswith("VirtualMac"):
            return
        if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and user == "runner":
            return
    raise RuntimeError("requires a disposable Apple Silicon test account")


def worker(resources, phase, token):
    require_guest()
    home = Path.cwd()
    if (not re.fullmatch("[a-f0-9]{32}", token) or home.name != "incake-native-" + token
            or home.resolve() != home or Path(sys.executable) != resources / "runtime/bin/python3.12"):
        raise RuntimeError("wrong native test environment")
    if phase in ("switch", "reopen"):
        import webview
        start = webview.start

        def exercise():
            window = webview.windows[0]
            try:
                if not window.events.loaded.wait(40):
                    raise RuntimeError("native page did not load")
                for _ in range(100):
                    if window.evaluate_js("!!document.getElementById('root')?.innerText?.trim()"):
                        break
                    time.sleep(.15)
                else:
                    raise RuntimeError("blank window")
                script = """(async () => {
                    const books = async () => (await (await fetch('/api/workspaces')).json()).current
                    const before = await books()
                    if (SWITCH) {
                      await fetch('/api/workspace', {method:'POST',headers:{'Content-Type':'application/json'},
                       body:JSON.stringify({id:'second'})})
                    }
                    window.incakeResult = [before, await books()]
                })(); true"""
                window.evaluate_js(script.replace("SWITCH", json.dumps(phase == "switch")))
                for _ in range(100):
                    result = window.evaluate_js("window.incakeResult || null")
                    if result:
                        (home / phase).write_text(json.dumps(result))
                        break
                    time.sleep(.1)
            finally:
                window.destroy()

        def start_test(**kwargs):
            return start(exercise, **kwargs)
        webview.start = start_test
        sys.argv = [str(resources / "launch.py")]
        runpy.run_path(sys.argv[0], run_name="__main__")
        return
    sys.path[:0] = [str(resources / "app/scripts"), str(resources / "app")]
    from core import secretbox, secretbox_macos as native
    if native.SERVICE != "io.github.leslieeeth.incake.secretbox.v1":
        raise RuntimeError("public keychain namespace drift")
    native.DEFAULT_KEY_ID = native.SERVICE + ".upgrade-" + token
    file = home / "synthetic.yaml"
    value = "test: " + token
    if phase == "write":
        secretbox.write_secret_file(file, value)
        if value in file.read_text():
            raise RuntimeError("unencrypted test record")
    elif phase == "clear":
        sec = native._security()
        status = sec.SecItemDelete(native._query(sec, native.DEFAULT_KEY_ID))
        if status not in (sec.errSecSuccess, sec.errSecItemNotFound):
            raise RuntimeError("could not remove synthetic key")
        return
    elif phase == "prepare":
        from core import workspaces
        data = home / "Library/Application Support/incake"
        workspaces.create_ledger("Second", home=data,
                                 policy_template=resources / "app/config/policy-template.yaml")
        (data / "desktop-updates.json").write_text('{"automatic":false}')
        return
    elif phase != "read":
        raise ValueError("unknown native check")
    if secretbox.read_secret_file(file) != value:
        raise RuntimeError("credential changed across builds")


def verify(previous, candidate):
    require_guest()
    for app in [*previous, candidate]:
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    with tempfile.TemporaryDirectory(prefix="incake-native-lab-") as folder:
        for old in previous:
            token = uuid4().hex
            home = Path(folder).resolve() / ("incake-native-" + token)
            home.mkdir(mode=0o700)
            env = dict(HOME=str(home), TMPDIR=str(home), PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                       RUNNER_ENVIRONMENT=os.environ.get("RUNNER_ENVIRONMENT", ""))

            def call(app, phase):
                resources = app / "Contents/Resources"
                subprocess.run([resources / "runtime/bin/python3.12", "-IB", "-X", "utf8",
                                Path(__file__).resolve(), resources, phase, token],
                               env=os.environ if phase in ['write','read','clear'] else env, cwd=home, check=True, timeout=90)
            try:
                call(old, "write")
                call(candidate, "read")
            finally:
                call(old, "clear")
        subprocess.run([candidate / "Contents/MacOS/Ledger", "--initialize"], env=env,
                       cwd=home, check=True, stdout=subprocess.PIPE, timeout=60)
        call(candidate, "prepare")
        for phase, expected in (("switch", ["main", "second"]), ("reopen", ["second", "second"])):
            call(candidate, phase)
            if json.loads((home / phase).read_bytes()) != expected:
                raise RuntimeError("native ledger restore failed")
        print("Native credential reads and two window sessions passed.", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--verify":
        paths = [Path(p).resolve() for p in sys.argv[2:]]
        if len(paths) < 2:
            raise ValueError("expected old builds and one candidate")
        verify(paths[:-1], paths[-1])
    else:
        worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
