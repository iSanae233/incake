"""上传 API 的守护测试。

沙箱与 test_api_ops.py 同法：真起 Flask app、真写文件、真 spawn 子进程。
重点是那条**按路径分流的体积上限**——全局调大 MAX_CONTENT_LENGTH 会把
JSON 端点的防线一起拆掉，且失效时毫无症状（坑 26）。
"""

import io
import sys
import time
from pathlib import Path

import pytest
from flask import Flask

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import api_ops  # noqa: E402
from scripts import api_routes
from core import runs, setup, uploads  # noqa: E402

FAKE_CLOSE_MONTH = """
import sys, time
time.sleep(30)
"""

PDF = b"%PDF-1.4\nfake\n"


def make_app(root, scripts_root):
    app = Flask(__name__)
    api_ops.register(app, root, scripts_root=scripts_root)
    return app.test_client()


@pytest.fixture
def ws(tmp_path):
    """scripts_root 指向 tmp_path，close_month 是假的（起任务不会真结账）。

    先选好资产——上传清单只认选中的来源（v2）。
    """
    (tmp_path / "scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "close_month.py").write_text(
        FAKE_CLOSE_MONTH, encoding="utf-8")
    setup.save(tmp_path, [{"channel": "hsbc", "tail": "3638"},
                          {"channel": "kraken"}])
    yield tmp_path, make_app(tmp_path, tmp_path)
    for rid, p in list(runs._procs.items()):
        try:
            p.kill()
            p.wait(timeout=5)
        except Exception:
            pass
        runs._procs.pop(rid, None)


def upload(c, month="2026-08", channel="hsbc", name="x.pdf", data=PDF, **form):
    return c.post(f"/api/uploads/{month}",
                  data={"channel": channel, "file": (io.BytesIO(data), name),
                        **form},
                  content_type="multipart/form-data")


# ── 清单 ────────────────────────────────────────────────────────

def test_state_endpoint(ws):
    """只回**选中的**来源：这个沙箱只选了汇丰 + Kraken。"""
    _, c = ws
    d = c.get("/api/uploads/2026-08").get_json()
    assert d["complete"] is False
    assert [r["id"] for r in d["channels"]] == ["hsbc"]
    assert [r["id"] for r in d["api"]] == ["kraken"]


def test_state_bad_month(ws):
    _, c = ws
    assert c.get("/api/uploads/2026-8").status_code == 400


# ── 全角数字不得穿过月份校验 ─────────────────────────────────────

FULLWIDTH = "２０２６-０８"
MIXED = "2026-０8"


@pytest.mark.parametrize("month", [FULLWIDTH, MIXED])
def test_fullwidth_month_rejected_by_api(ws, month):
    ""






    _, c = ws
    assert c.get(f"/api/uploads/{month}").status_code == 400
    r = upload(c, month=month)
    assert r.status_code == 400
    assert c.post("/api/runs", json={"month": month, "stage": "extract"}
                  ).status_code == 400


@pytest.mark.parametrize("name,rx", [
    ("api_ops.MONTH_RE", api_routes.MONTH_RE),
    ("channels.MONTH_RE", __import__("config.channels", fromlist=["x"]).MONTH_RE),
    ("month_state.MONTH_RE",
     __import__("core.month_state", fromlist=["x"]).MONTH_RE),
    ("runs._MONTH_RE", __import__("core.runs", fromlist=["x"])._MONTH_RE),
    ("booking.MONTH_RE", __import__("core.booking", fromlist=["x"]).MONTH_RE),
])
def test_all_month_regexes_are_ascii_only(name, rx):
    assert rx.fullmatch("2026-08"), f"{name} 连正常月份都不认"
    assert not rx.fullmatch(FULLWIDTH), f"{name} 放行了全角数字"
    assert not rx.fullmatch(MIXED), f"{name} 放行了半全角混排"


def test_fullwidth_month_creates_no_directory(ws):
    root, c = ws
    upload(c, month=FULLWIDTH)
    assert not (root / "imports").exists() or \
        [p.name for p in (root / "imports").iterdir()] == []


# ── 上传 ────────────────────────────────────────────────────────

def test_upload_renames_to_canonical(ws):
    root, c = ws
    r = upload(c, name="随便什么名字.pdf")
    assert r.status_code == 201
    assert r.get_json()["name"] == "hsbc-2026-08.pdf"
    assert (root / "imports" / "2026-08" / "hsbc-2026-08.pdf").read_bytes() == PDF


def test_upload_then_state_shows_it(ws):
    _, c = ws
    upload(c)
    d = c.get("/api/uploads/2026-08").get_json()
    assert next(r for r in d["channels"] if r["id"] == "hsbc")["uploaded"] is True
    assert not any(m["channel"] == "hsbc" for m in d["missing"])


def test_upload_wrong_extension(ws):
    _, c = ws
    r = upload(c, name="a.xlsx")
    assert r.status_code == 400
    assert r.get_json()["field"] == "file"


def test_upload_api_channel_refused(ws):
    _, c = ws
    r = upload(c, channel="kraken", name="kraken.yaml", data=b"key: x")
    assert r.status_code == 400
    assert "secrets" in r.get_json()["detail"]


def test_upload_credential_refused(ws):
    _, c = ws
    r = upload(c, name="secrets.yaml", data=b"key: x")
    assert r.status_code == 400


def test_upload_missing_file_field(ws):
    _, c = ws
    r = c.post("/api/uploads/2026-08", data={"channel": "hsbc"},
               content_type="multipart/form-data")
    assert r.status_code == 400


def test_duplicate_needs_overwrite(ws):
    _, c = ws
    assert upload(c).status_code == 201
    r = upload(c, data=PDF + b"v2")
    assert r.status_code == 409
    assert r.get_json()["reason"] == "exists"
    assert upload(c, data=PDF + b"v2", overwrite="1").status_code == 201


# ── 体积上限按路径分流 ───────────────────────────────────────────

def test_json_endpoint_keeps_1mib_limit(ws):
    """坑 26 的防线不能因为要支持上传就被顺手拆掉。"""
    _, c = ws
    assert c.application.config["MAX_CONTENT_LENGTH"] == 1024 * 1024
    r = c.post("/api/runs", data=b"x" * (2 * 1024 * 1024),
               content_type="application/json")
    assert r.status_code == 413


def test_upload_route_allows_bigger_body(ws):
    ""
    _, c = ws
    big = b"%PDF-1.4\n" + b"x" * (1536 * 1024)
    assert upload(c, data=big).status_code == 201


def test_upload_route_still_has_a_ceiling(ws, monkeypatch):
    monkeypatch.setattr(api_routes, "UPLOAD_BODY_LIMIT", 4096)
    r = upload(c=ws[1], data=b"%PDF-1.4\n" + b"x" * 8192)
    assert r.status_code == 413
    # 读流阶段就被拒的超大文件同样给产品语言（坑 188 附带：上限对齐 8 MB）
    detail = r.get_json()["detail"]
    assert "8 MB" in detail and "Request Entity" not in detail


# ── 删除 ────────────────────────────────────────────────────────

def test_delete_works(ws):
    root, c = ws
    upload(c)
    r = c.delete("/api/uploads/2026-08/hsbc-2026-08.pdf")
    assert r.status_code == 200
    assert not (root / "imports" / "2026-08" / "hsbc-2026-08.pdf").exists()


def test_delete_missing(ws):
    _, c = ws
    assert c.delete("/api/uploads/2026-08/hsbc-2026-08.pdf").status_code == 400


def test_delete_traversal_blocked(ws):
    root, c = ws
    (root / "main.bean").write_text("x", encoding="utf-8")
    r = c.delete("/api/uploads/2026-08/..%2F..%2Fmain.bean")
    assert r.status_code in (400, 404)
    assert (root / "main.bean").exists()


# ── 同源与占用 ──────────────────────────────────────────────────

def test_cross_site_upload_rejected(ws):
    _, c = ws
    r = c.post("/api/uploads/2026-08",
               data={"channel": "hsbc", "file": (io.BytesIO(PDF), "a.pdf")},
               content_type="multipart/form-data",
               headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_upload_blocked_while_run_active(ws):
    """extract 正在读 imports/，中途加文件会让「这笔到底并没并」变得含糊。"""
    root, c = ws
    started = c.post("/api/runs", json={"month": "2026-08", "stage": "apply"})
    assert started.status_code == 201
    deadline = time.time() + 5
    while time.time() < deadline and runs.active(root) is None:
        time.sleep(0.02)
    assert upload(c).status_code == 409
    assert c.delete("/api/uploads/2026-08/hsbc-2026-08.pdf").status_code == 409


# ── 识别复核 ────────────────────────────────────────────────────

def test_identify_endpoint(tmp_path):
    """scripts_root 指向真仓库，跑真 importer。"""
    c = make_app(tmp_path, ROOT)
    d = tmp_path / "imports" / "2026-08"
    d.mkdir(parents=True)
    (d / "junk-2026-08.csv").write_bytes(b"a,b\n1,2\n")
    r = c.post("/api/uploads/2026-08/identify")
    assert r.status_code == 200
    assert r.get_json()["unrecognized"] == ["junk-2026-08.csv"]


def test_identify_empty_month(tmp_path):
    c = make_app(tmp_path, ROOT)
    assert c.post("/api/uploads/2026-08/identify").get_json()["ran"] is False
