"""Send one request to the isolated importer in the active task process group."""
import json
import os
import subprocess
import sys
from pathlib import Path

from core.contracts.run_logging import debug_lines
from core.contracts.source_job import VERSION, SourceJobResult, SourceReports


def run(root, code_root, command, request):
    root = Path(root).resolve()
    env = {key: value for key, value in os.environ.items()
           if not (key.startswith("LEDGER_") and key.endswith("_REPORT"))}
    env.update(LEDGER_ROOT=str(root), LEDGER_MONTH=request["month"], PYTHONUTF8="1")
    print(debug_lines(f"·· import.py {command} ({request['month']})"), flush=True)
    data = json.dumps(dict(schema=VERSION, root=str(root), command=command, request=request),
                      ensure_ascii=False).encode("utf-8")
    stream = sys.stderr
    try:
        stream.fileno()
    except (AttributeError, OSError, ValueError):
        stderr = subprocess.PIPE
    else:
        stderr = stream
    desktop = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    # Inherit the worker's process group. A Stop or root lease recovery still
    # terminates the provider along with its owner.
    child = subprocess.run([sys.executable, str(code_root / "import.py"), "source-job"],
                           cwd=code_root, env=env, input=data,
                           stdout=subprocess.PIPE, stderr=stderr, **desktop)
    if stderr == subprocess.PIPE and stream is not None and child.stderr:
        stream.write(child.stderr.decode("utf-8", errors="replace"))
        stream.flush()
    try:
        reply = json.loads(child.stdout)
        if (not isinstance(reply, dict) or reply.get("schema") != VERSION
                or not isinstance(reply.get("result"), dict)):
            raise ValueError("invalid source response")
        value = reply["result"]
        if child.returncode and command in ("source-part", "source-combine") and not isinstance(value.get("error"), dict):
            raise ValueError("failed source request lacks its outcome")
        return SourceJobResult(child.returncode, value, SourceReports(**reply["reports"]))
    except (TypeError, KeyError, ValueError):
        error = (dict(code="source_process_failed", detail="识别子任务未完整结束，请重试。")
                 if child.returncode else
                 dict(code="source_response_missing", detail="识别结果不完整，请重试。"))
        return SourceJobResult(child.returncode or 1, {"error": {**error, "recovery_action": "retry"}})
