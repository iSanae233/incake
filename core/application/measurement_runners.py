"""Order ledger measurement and replay over the selected file inputs."""

import contextlib
import io


ENGINE_ORDER = (("depreciate.py", "depreciate", True),
                ("fair_value.py", "fair_value", True),
                ("fx_reval.py", "fx_reval", True))


class EngineError(RuntimeError):
    """某条引擎在这个数据根上跑不出来。`.engine` = 引擎名，`.tail` = 输出尾巴。"""

    def __init__(self, engine, tail, log=None):
        super().__init__(f"{engine} 跑不出来：{tail}")
        self.engine, self.tail, self.log = engine, tail, list(log or [])


def run_exchange(root, month, *, files, counterparty_sources, **options):
    from core.engines.measure_fx import run

    return run(root, month, files=files, counterparty_sources=counterparty_sources, **options)


def _engine_entries(files, exchange, *, from_month=None, history_root=None, enable_settlement=False):
    from functools import partial
    from core.application.depreciation import run as depreciate
    from core.engines.measure_fair_value import run as fair_value

    return {
        "depreciate": partial(depreciate, files=files),
        "fair_value": partial(fair_value, files=files, from_month=from_month, history_root=history_root),
        "fx_reval": partial(exchange, from_month=from_month,
                            enable_settlement=enable_settlement),
    }


def measure_month(root, through, *, files, exchange, from_month=None):
    """Run in worker order; each engine sees its predecessor's published facts."""
    from core.contracts.errors import CloseError

    entries = _engine_entries(files, exchange, from_month=from_month, enable_settlement=True)
    for _name, module, needs_month in ENGINE_ORDER:
        try:
            run = entries[module]
            run(root, through) if needs_month else run(root)
        except Exception as exc:
            raise CloseError(f"月末计量未完成：{exc}", code=1, debug=f"core.engines.{module}") from exc


def run_all(root, month, engines=ENGINE_ORDER, *, files, exchange, from_month=None, history_root=None):
    """Run an ordered replay on a candidate, returning each engine's bounded log."""
    entries = _engine_entries(files, exchange, from_month=from_month, history_root=history_root)
    log = []
    for name, module, needs_month in engines:
        run = entries[module]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                run(root, month) if needs_month else run(root)
        except Exception as exc:
            tail = (buf.getvalue() + f"\n{type(exc).__name__}: {exc}").strip()[-800:]
            log.append(dict(engine=name, code=1, tail=tail))
            raise EngineError(name, tail, log) from exc
        log.append(dict(engine=name, code=0, tail=buf.getvalue().strip()[-800:]))
    return log
