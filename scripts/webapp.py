"""Local Flask application shared by the desktop launcher and the HTTP server."""
import os
import sys
from pathlib import Path
from flask import Flask, redirect, send_from_directory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from core.engines.report_common import month_rates_fn
from core import report_model as rm
from scripts import api_ops, report_routes

app = Flask(__name__, static_folder="webstatic", static_url_path="/static")
workspace = api_ops.register(app, ROOT)
queries = workspace.queries
reports = report_routes.ReportRoutes(queries, workspace.list_archives, api_ops.resolve_root)
reports.register(app)

build_registers = reports.build_registers
ccys = reports.ccys
cached = reports.cached
daily_is_model = reports.daily_is_model
data_root = reports.data_root
eq_tech = reports.eq_tech
is_model = reports.is_model
load_all = reports.load_all
rates_at = reports.rates_at
recon_status = reports.recon_status
split_holdings = reports.split_holdings
_invest_payload = reports._invest_payload
all_feed_rows = reports.all_feed_rows
from config.policy import currencies_of
from scripts.report_routes import (
    _to_cny, build_feed_all, build_sankey_data, month_last_day, months_available,
    num, portfolio_report, rr, sankey,
)


@app.route("/")
def shell():
    return redirect("/app")


@app.route("/m/<path:_rest>")
def legacy(_rest):
    return redirect("/app")


# 结账流程页（React，构建产物在 scripts/webstatic/app/）。
# 资源本身由 Flask 内建的 /static/ 处理器伺服；这里只负责把所有 /app/* 深层
# 路由都回到 index.html，否则刷新页面会 404。
@app.route("/app")
@app.route("/app/<path:_p>")
def spa(_p=None):
    d = ROOT / "scripts" / "webstatic" / "app"
    if not (d / "index.html").exists():
        return ("结账流程页尚未构建。请在 web/ 目录下运行：npm ci && npm run build",
                503, {"Content-Type": "text/plain; charset=utf-8"})
    return send_from_directory(d, "index.html")


def migrate_secrets():
    ""














    from core import credentials as _credentials
    from core.application import account_setup as _setup
    from core import workspaces as _workspaces
    for _name in _credentials.migrate(_workspaces.main_root(ROOT)):
        print(f"·· 凭据已加密静存: config/secrets/{_name}")



    _roots = [_workspaces.main_root(ROOT)]
    try:
        _roots += [Path(r["root"]) for r in _workspaces.ledgers()
                   if r.get("root")]
    except Exception:
        pass
    for _r in dict.fromkeys(_roots):
        try:
            from core.adapters.setup_document import load as read_setup, write as write_setup
            _n = _setup.migrate_secrets(_r, read_setup=read_setup, write_setup=write_setup, add_secrets=_credentials.add_need_secrets)
        except Exception as _e:          # 迁移失败不挡启动：明文仍在原处
            print(f"！账单密码迁移未完成（{_r.name}）：{_e}")
            continue
        if _n:
            print(f"·· 账单密码已迁入加密库：{_n} 条（{_r.name}）")


if __name__ == "__main__":
    app.config["INCAKE_REQUIRE_SCOPE"] = True
    migrate_secrets()






    app.run(host=os.environ.get("LEDGER_HOST", "127.0.0.1"),
            port=int(os.environ.get("LEDGER_PORT", "5001")), debug=False)
