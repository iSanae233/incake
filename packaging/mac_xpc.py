"""Build a signed, application-scoped XPC reader inside a Mac bundle."""
from hashlib import sha256
from pathlib import Path
import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile

IDENTIFIER = "io.github.leslieeeth.incake.CSVBroker"
SOURCE = Path(__file__).resolve().with_name("csv_xpc.m")
ENTITLEMENTS = {"com.apple.security.app-sandbox": True}

WASM = SOURCE.parent / "csv_wasm/reader.wasm"

def signing_policy(contents, lab):
    if lab and (contents.parts[-3:] != ("build", "incake-csv-test", "Contents")
                or contents.resolve() != contents or any(p.endswith(".app") for p in contents.parts)):
        raise ValueError("lab tests require a standalone harness")
    return dict(ENTITLEMENTS)


def build(contents, version, *, lab=False):
    contents = Path(contents)
    policy = signing_policy(contents, lab)
    helper = contents / "Helpers/CSVBroker.app"
    service = helper / "Contents/XPCServices" / (IDENTIFIER + ".Reader.xpc")
    manifest = SOURCE.with_name("mac-source-sha256.json")
    if manifest.exists() and sha256(SOURCE.read_bytes()).hexdigest() != json.loads(
            manifest.read_bytes()).get("packaging/csv_xpc.m"):
        raise ValueError("unverified native reader source")
    if WASM.is_symlink() or WASM.resolve()!=WASM:
        raise ValueError("invalid module path")
    data = WASM.read_bytes()
    module_sha = sha256(data).hexdigest()
    host = contents / "Resources/app/core/adapters/csv_service.py"
    if not host.exists():
        host = SOURCE.parents[1] / "core/adapters/csv_service.py"
    if f'WASM_SHA256 = "{module_sha}"' not in host.read_text():
        raise ValueError("unverified wasm reader")
    env = dict(PATH="/usr/bin:/bin:/usr/sbin:/sbin", HOME=os.environ["HOME"],
               TMPDIR=tempfile.gettempdir())

    def run(*args):
        subprocess.run(args, env=env, check=True, timeout=90, stdin=subprocess.DEVNULL)

    with tempfile.TemporaryDirectory() as tmp:
        entitlements = Path(tmp) / "sandbox.plist"
        entitlements.write_bytes(plistlib.dumps(policy))
        # Pair the two signed components without giving the sandboxed service
        # permission to inspect its enclosing application on disk.
        pair = sha256(SOURCE.read_bytes() + version.encode("ascii") + entitlements.read_bytes() + data).hexdigest()
        for bundle, name in ((service, "Reader"), (helper, "CSVBroker")):
            exe = bundle / "Contents/MacOS" / name
            exe.parent.mkdir(parents=True)
            reader = bundle == service
            info = dict(CFBundleIdentifier=IDENTIFIER + (".Reader" if reader else ""),
                        CFBundleExecutable=name, CFBundleName=name, CFBundleInfoDictionaryVersion="6.0",
                        CFBundleVersion=version.split("-beta.")[-1], CFBundleShortVersionString=version.split("-")[0],
                        CFBundlePackageType="XPC!" if reader else "APPL")
            if reader:
                target = service / "Contents/Resources/reader.wasm"
                target.parent.mkdir()
                target.write_bytes(data)
                info["XPCService"] = dict(ServiceType="Application", RunLoopType="dispatch_main")
            else:
                info["LSBackgroundOnly"] = True
                info["InCakeParserBuild"] = pair
            (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
            defines = (("-DINCAKE_READER", '-DBROKER_BUILD="' + pair + '"') if reader
                       else ('-DREADER_REQUIREMENT="cdhash H\\"' + digest + '\\""',))
            run("/usr/bin/xcrun", "clang", "-mmacosx-version-min=12.0", "-Wall", "-Werror", "-O2",
                "-fobjc-arc", "-fblocks", "-framework", "Foundation", "-framework", "Security",
                *defines, "-framework", "JavaScriptCore", '-DMODULE_SHA="' + module_sha + '"',
                SOURCE, "-o", exe)
            run("/usr/bin/codesign", "-s", "-", "-f", "--timestamp=none",
                *(["--entitlements", entitlements] if reader else []), bundle)
            if reader:
                description = subprocess.check_output(["/usr/bin/codesign", "-dvvv", service],
                                                      env=env, stderr=subprocess.STDOUT, text=True)
                digest = re.search(r"(?m)^CDHash=([a-f0-9]{40})$", description)[1]
                run("/usr/bin/codesign", "--verify", "--strict", '-R=cdhash H"' + digest + '"', service)
                signed = subprocess.check_output(["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", service],
                                                 env=env, stderr=subprocess.DEVNULL)
                if plistlib.loads(signed) != policy:
                    raise ValueError("unexpected service entitlements")
            else:
                requirement = f'identifier "{IDENTIFIER}" and info[InCakeParserBuild] = "{pair}"'
                run("/usr/bin/codesign", "--verify", "--strict", "-R=" + requirement, helper)
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", helper)
    return exe
