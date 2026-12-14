"""Task log and legacy subprocess adapter."""
import os
import subprocess
import sys

from core.contracts.run_logging import debug_lines
from core.contracts.errors import CloseError


def say(text):
    """普通行（产品语言）。"""
    print(text, flush=True)


def debug(text):
    """调试行：逐行加 `[debug] ` 前缀（多行信息每一行都带）。"""
    print(debug_lines(text), flush=True)


def run_child(code_root, cmd, *, env):
    # pythonw 的默认二跳不保留标准流；显式转发任务日志，并禁止交互输入。
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    streams = {"stdout": sys.stdout, "stderr": sys.stderr}
    forwarded = {}
    for name, stream in streams.items():
        if stream is None:
            continue
        try:
            stream.fileno()
        except (AttributeError, OSError, ValueError):

            forwarded[name] = stream
    result = subprocess.run(cmd, cwd=code_root, env=env,
                            **{name: subprocess.PIPE if name in forwarded else stream
                               for name, stream in streams.items()},
                            stdin=subprocess.DEVNULL, **kwargs)
    for name, stream in forwarded.items():
        output = getattr(result, name)
        if output:
            stream.write(output.decode(env.get("PYTHONIOENCODING", "utf-8").split(":", 1)[0],
                                       errors="replace"))
            stream.flush()
    return result


def run(root, code_root, *args, exe=None, extra_env=None):
    cmd = [exe or sys.executable, *map(str, args)]
    debug("·· " + " ".join(map(str, args if exe is None else cmd)))
    # Legacy CLI subprocesses still accept their root through the environment.
    r = run_child(code_root, cmd, env=dict(os.environ, PYTHONUTF8="1", LEDGER_ROOT=str(root),
                                **(extra_env or {})))
    if r.returncode != 0:
        # 子进程已经把自己的报错打给用户了——这里只负责把退出码原样带出去
        raise CloseError(code=r.returncode)
