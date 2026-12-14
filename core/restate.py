"""重述差异报告：政策/估计变更涉已结期间时，确认前先把**全报表**的差异摆出来。

目标架构 §7 流程 4 的落地（`docs/architecture-v2.md`）：

    政策/估计变更 → 算影响范围 → 涉已结期间则出重述差异报告
    → **用户看着数字确认** → 重述并存档；历次存档不动

为什么必须是「全报表」而不是「折旧影响」：`core/policy_change.py:_depreciation_impact`
只回答「折旧分录会被改写几条」。那个数字回答不了用户真正要确认的问题——
**已经发出去的那份资产负债表和利润表，会变成什么样**。折旧变了，累计折旧、
资产总计、净利润、期末权益全跟着变；公允价值与汇兑损益的口径变更更是一条
折旧数字都不动。让人在「重算 12 条分录」上按下不可逆的确认，等于没有预览。

## 机制：临时副本 + 真引擎 + 同一份渲染器

一次 `diff_preview` 做四件事，全部在 `tempfile` 的临时副本里：

1. **拷输入**：名单直接复用 `core/close_archive.input_files()`
   （= `ledger_cache.SIG_FILES/SIG_GLOBS`，坑 45 的同一份名单）。副本保持
   相对布局，可以直接当 `LEDGER_ROOT` 用。`prices.bean` 在名单里，所以副本
   里的引擎**不触网**、结果确定。
2. **写候选**：政策修订追加进副本的 `config/policy-changes.yaml`，并把
   `set` 同步进副本的 `config/policy.yaml`——**两处都要写**。
   `policy.effective(month)` 走的是 changes 文件，可 `fair_value` /
   `fx_reval` / `depreciation_schedule` 的 rounding/start 读的是 policy.yaml
   的模块级常量。只写一处，一半的键会静默不生效（坑 21 的同族形态：
   数字纹丝不动，用户以为口径变了）。逐件估计候选同理写进 `durables.yaml`。
3. **跑引擎**：`depreciate` / `fair_value` / `fx_reval` 依次在副本上跑一遍
   （`core.engines.run_all(副本, 目标月)`，**进程内**），重写副本的三个自动
   生成 `.bean`。
   曾经必须起子进程，是因为三个引擎的数据根是**模块级常量**
   （`ROOT = LEDGER_ROOT or CODE_ROOT`），进程内 import 一次就钉死了，长驻
   Flask 里跑的永远是主账本（坑 35 第三形态 / 坑 51）。待办 11③ 把引擎
   `run(root, month)` 参数化之后这条约束解除，于是这里改为进程内调用——
   省掉三次解释器启动 + beancount import，重述预览耗时降到原来的三分之一
   左右（待办 12）。**`scripts/close_month.py` 的 close 阶段照旧走子进程**：
   那里要的是「一步一进程、日志分段、可中断」的运行模型（坑 24），与这里
   要的「一次纯计算」不是一回事。
4. **逐月对拎**：受影响月份区间（生效月起至最后已结月）各算一份
   `report_json.statements_payload`——**副本一份、真根一份**，币种表与外币
   折算技术科目按各自 root 注入（`currencies_of(root)` / `eq_tech_of(root)`，
   坑 47/坑 18：缺省注入等于拿今天的口径去算另一个工作区）。

「前」取的是**真根现状**，不是「副本里不改候选跑一遍」的理论基线。这是刻意的：
用户要确认的是「我现在这份已出的报表 → 确认后重出会变成什么样」，而不是
两套政策的学术对比。真根的自动生成件若已经落后于政策，那份落后本来就会在
下次重出时体现，差异报告如实带上它才是诚实的。

## 不撒谎的金闸

`tests/test_restate.py::test_empty_candidate_diff_is_all_zero`：**空候选
（不改任何值）→ 差异报告全零**。这条不是冒烟测试，是整个机制的可信度前提——
拷贝、写盘、跑三个引擎、重新加载账本，中间任何一步引入非确定性（时间戳进了
金额、币种表串了、引擎读错根），零差异就会变成非零。它一旦飘，上面所有数字
都不能信。**它同时是引擎 root 参数化的验收闸**：参数化写错一处，进程内跑的
就是主账本而不是副本，这里立刻非零。

## 纪律

- **真根只读**：全程不写真根一个字节，`finally` 里整棵临时树删掉。
- **不自动重跑任何 close**：写入追溯修订之后，受影响月的 `month_state` 会
  因政策摘要变化自动亮「会计政策已变更 → 重出报表」（现成机制，
  `core/month_state.py`）。用户逐月重出，`core/close_archive.py` 自动留新版本，
  旧口径存档一个字节不动（P4a 已保证）——**这是敢放宽追溯硬拦的前提**。
"""

import copy
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

import yaml

from core.domain import policy_rules as policy
from core.application import month_status as month_state
from core.application.measurement_runners import EngineError

CODE_ROOT = Path(__file__).resolve().parents[1]

# 金额差异的重要性下沿：与 report_json 的 round(2) 同量级，
# 低于它的尾差不标「有变化」（否则浮点尾巴会让每个月都亮红）
EPS = 0.005

# 三条月末计量引擎的名字与顺序，**单一来源是 `core.engines.ENGINE_ORDER`**
# （与 `scripts/close_month.py:stage_close` 的子进程链同名同序；顺序不能乱：
# fair_value / fx_reval 的输入含 depreciation 之后的账面余额）。这里不再另
# 抄一份——抄一份就是「哪天两边顺序不一致」的入口。

# 旧的子进程超时（秒）。进程内调用没有可杀的子进程，这个数值**不再生效**，
# 保留只为不破坏既有调用签名（`diff_preview(..., timeout=...)`）。
# 三条引擎都是纯计算、不触网（价格来自副本里的 prices.bean），卡住 = bug。
ENGINE_TIMEOUT = 600


class RestateError(RuntimeError):
    """差异报告算不出来。调用方**不得吞掉**——算不出差异就不该让人确认。"""


# ── 候选 ────────────────────────────────────────────────────────
#
# 候选有两种载体，对应界面上的两个入口：
#   · {"amendment": {...}}  政策页的一条修订（写 policy-changes.yaml + policy.yaml）
#   · {"estimates": [{"id": ..., "estimate": {...}}]}  台账页的逐件估计（写 durables.yaml）
# 两者可同时给。`effective_from` 可在顶层显式给出——空候选（不改任何值）
# 要能指定「从哪个月开始对拎」，那正是金闸测试的用法。

def effective_month(candidate):
    """候选的生效月（YYYY-MM）；给不出返回 None。"""
    cand = candidate or {}
    top = str(cand.get("effective_from") or "")
    if top:
        return top
    am = cand.get("amendment") or {}
    if am.get("effective_from"):
        return str(am["effective_from"])
    months = [str(e.get("estimate", {}).get("from") or "")
              for e in (cand.get("estimates") or [])]
    months = [m for m in months if m]
    return min(months) if months else None


def _changes_echo(root, candidate, eff, *, policy_files):
    """变更条目回显：`{键, 变更前, 变更后, 档位, 准则依据}`。

    「变更前」取**生效月当时**的有效值（`policy.effective(eff)`），不是
    policy.yaml 的当前值——同月已有其他修订时两者不同（坑 28①）。
    """
    root = Path(root)
    out = []
    am = (candidate or {}).get("amendment") or {}
    sets = am.get("set") or {}
    if sets:
        pol, changes = policy_files.pair(root)
        from core.domain.policy_decisions import proposed_items

        candidate = {**am, "effective_from": eff, "id": am.get("id") or "AM-CANDIDATE"}
        for item in proposed_items(candidate, pol, changes):
            tier = item["tier"]
            out.append({"key": item["key"], "before": item["before"], "after": item["after"],
                        "tier": tier, "tier_cn": policy.TIER_CN[tier], "basis": item["standard"]})
    for ent in (candidate or {}).get("estimates") or []:
        est = ent.get("estimate") or {}
        for field in ("life_months", "residual_rate", "method"):
            if est.get(field) is None:
                continue
            out.append({"key": f"固定资产「{ent.get('id', '')}」{field}",
                        "before": None, "after": est[field],
                        "tier": "estimate", "tier_cn": policy.TIER_CN["estimate"],
                        "basis": "IAS 16.51；IAS 8.36"})
    return out


# ── 临时副本 ────────────────────────────────────────────────────

def _stage(root, months, *, runtime):
    """把数据根按归档输入名单拷进临时副本，返回 (临时树根, 副本数据根)。

    名单复用 `close_archive.input_files()`——**不在这里另起一份**（那份名单
    的纪律见 `core/close_archive.py` 纪律 2：加载器读什么就得拷什么，
    漏一个文件的症状是「差异报告少了一块，且不报错」）。
    """
    root = Path(root)
    tmp = Path(tempfile.mkdtemp(prefix="ledger-restate-"))
    dst = tmp / "root"
    for rel in runtime.inputs_for_months(root, months or ()):
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, target)
    return tmp, dst


def _apply_candidate(dst, candidate):
    """把候选写进副本。真根一个字节都不碰。"""
    from core.domain.policy_decisions import updated_projection

    cand = candidate or {}
    am = cand.get("amendment") or {}
    if am.get("set"):
        cp = dst / "config" / "policy-changes.yaml"
        doc = (yaml.safe_load(cp.read_text(encoding="utf-8")) or {}) \
            if cp.exists() else {}
        ams = list(doc.get("amendments") or [])
        rec = copy.deepcopy(am)
        rec.setdefault("id", "AM-CANDIDATE")
        ams.append(rec)
        doc["amendments"] = ams
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False,
                                     width=100), encoding="utf-8")
        # policy.yaml 也要跟进——见模块文档串第 2 条（只写一处等于半生效）
        pp = dst / "config" / "policy.yaml"
        if pp.exists():
            raw = yaml.safe_load(pp.read_text(encoding="utf-8")) or {}
            updated_projection(raw, doc, am["set"])
            pp.write_text(yaml.safe_dump(raw, allow_unicode=True,
                                         sort_keys=False, width=100),
                          encoding="utf-8")

    ests = cand.get("estimates") or []
    if ests:
        dp = dst / "config" / "durables.yaml"
        items = (yaml.safe_load(dp.read_text(encoding="utf-8")) or []) \
            if dp.exists() else []
        by_id = {str(it.get("id")): it for it in items}
        for ent in ests:
            it = by_id.get(str(ent.get("id")))
            if it is None:
                continue
            line = list(it.get("estimates") or [])
            line.append({k: v for k, v in (ent.get("estimate") or {}).items()
                         if v is not None})
            it["estimates"] = sorted(line, key=lambda e: str(e.get("from", "")))
        dp.write_text(yaml.safe_dump(items, allow_unicode=True, sort_keys=False,
                                     width=100), encoding="utf-8")


def _run_engines(dst, target_month, timeout=ENGINE_TIMEOUT, *, runtime, first_affected, history_root):
    ""
















    try:
        return runtime.replay(dst, target_month, from_month=first_affected, history_root=history_root)
    except EngineError as e:
        raise RestateError(f"{e.engine} 在候选口径下失败：{e.tail}") from e


# ── 报表对拎 ────────────────────────────────────────────────────

def _payloads(root, months, today, *, runtime, files):
    """逐月的 statements 载荷（`{月: 载荷 或 None}`）。

    渲染器与 `/api/statements`、结账归档物化件**是同一个**
    （`scripts/report_json.statements_payload`）——两套渲染器的话，差异报告
    比的是渲染差异而不是口径差异（坑 19/36/43 的同一个死法）。

    账本**每个 root 只加载一次**再逐月渲染：`close_archive._statements()` 是
    按月各加载一次的（它只算一个月），这里 N 个月照抄会白跑 N−1 次全量加载。
    """
    from core.statement_payloads import NoMonth, statements_payload

    entries = runtime.load_entries(root)      # 归档侧同一条容忍口径
    ccys = files.policy_files.currencies(root)                       # 币种表按各自 root 注入
    # 外币折算技术科目同理（坑 47）：改了 `fx.technical_equity` 的工作区，
    # 拿缺省值去算会把技术对冲科目当普通权益列报——差异报告里就成了
    # 「前后都错、但错得一样」，看不出来。
    eq_tech = files.policy_files.technical_equity(root)
    version = files.accounting_version(root)
    out = {}
    for m in months:
        try:
            out[m] = statements_payload(entries, m, today=today, ccys=ccys,root=root, initial_month=files.first_reporting_month(root),
                                        eq_tech=eq_tech,
                                        accounting_version=version,
                                        allow_empty=(Path(root)/'ledger'/m[:4]/(m[5:]+'.bean')).is_file())
        except NoMonth:
            out[m] = None
    return out


def _metrics(p):
    return {"net": p["is"]["net"], "assets": p["bs"]["a_cny"],
            "liabs": p["bs"]["l_cny"], "equity": p["bs"]["eq_total"]}


def _row(month, closed, before, after):
    if before is None or after is None:
        return {"month": month, "closed": closed, "available": False,
                "changed": False,
                "net_before": None, "net_after": None, "net_delta": 0.0,
                "assets_delta": 0.0, "liabs_delta": 0.0, "equity_delta": 0.0}
    b, a = _metrics(before), _metrics(after)
    d = {k: round(a[k] - b[k], 2) for k in b}
    return {
        "month": month, "closed": closed, "available": True,
        "net_before": b["net"], "net_after": a["net"], "net_delta": d["net"],
        "assets_before": b["assets"], "assets_after": a["assets"],
        "assets_delta": d["assets"],
        "liabs_before": b["liabs"], "liabs_after": a["liabs"],
        "liabs_delta": d["liabs"],
        "equity_before": b["equity"], "equity_after": a["equity"],
        "equity_delta": d["equity"],
        "changed": any(abs(v) > EPS for v in d.values()),
    }


# ── 入口 ────────────────────────────────────────────────────────

def affected_months(root, eff, closed=None, *, queries):
    """受影响月清单：生效月起、至最后已结账月止的已知月份（升序）。

    尚无已结账月 → 空清单（没有出过表，就没有要重述的东西）。
    """
    root = Path(root)
    closed = closed if closed is not None else month_state.last_closed_month(root, queries=queries)
    if not closed or not eff or str(eff) > str(closed):
        return []
    return [m for m in queries.month_reads.known_months(root)
            if str(eff) <= m <= str(closed)]


def diff_preview(root, candidate, today=None, timeout=ENGINE_TIMEOUT, *, queries, runtime):
    """候选口径下的**全报表差异报告**。纯计算，真根只读。

    `candidate`：`{"effective_from": "YYYY-MM", "amendment": {...},
    "estimates": [{"id": ..., "estimate": {...}}]}`（三段都可选；
    生效月给不出时从 amendment / estimates 里推）。

    返回见模块文档串；`ok=False` 时 `error` 说明为什么算不出来——
    **算不出差异就不该让人确认**，调用方不得把它当成「没有差异」。
    """
    root = Path(root)
    today = today or date.today()
    eff = effective_month(candidate)
    closed = month_state.last_closed_month(root, queries=queries)
    months = affected_months(root, eff, closed, queries=queries)

    base = {
        "ok": True,
        "effective_from": eff,
        "closed_through": closed,
        "affected_months": months,
        "changes": _changes_echo(root, candidate, eff, policy_files=queries.report_files.policy_files) if eff else [],
        "months": [],
        "cumulative": {"net_delta": 0.0, "assets_delta": 0.0,
                       "liabs_delta": 0.0, "equity_delta": 0.0},
        "engines": [],
        "unavailable": [],
        "changed": False,
        "error": None,
    }
    if not months:
        return base

    tmp = None
    try:
        tmp, dst = _stage(root, months, runtime=runtime)
        _apply_candidate(dst, candidate)
        base["engines"] = _run_engines(dst, months[-1], timeout, runtime=runtime,
                                       first_affected=months[0], history_root=root)
        after = _payloads(dst, months, today, runtime=runtime, files=queries.report_files)
        before = _payloads(root, months, today, runtime=runtime, files=queries.report_files)
    except RestateError as e:
        base["ok"] = False
        base["error"] = str(e)
        return base
    except Exception as e:                      # 加载失败/账本有错/拷贝失败
        base["ok"] = False
        base["error"] = f"差异报告算不出来：{type(e).__name__}: {e}"
        return base
    finally:
        if tmp is not None:
            # 引擎改进程内跑之后，副本的 policy.yaml / policy-changes.yaml 会
            # 留在 `config.policy` 的按路径 mtime 缓存里。每次预览一个新临时
            # 目录 = 一条永不复用的缓存条目，长驻 Flask 里只增不减。删树的同时
            # 把这两条也忘掉（缓存是纯推导物，忘了只是下次重读）。
            runtime.discard_tree(tmp)
            shutil.rmtree(tmp, ignore_errors=True)

    states = {m: month_state.month_state(root, m, queries=queries)["state"] for m in months}
    rows = [_row(m, states.get(m) == "closed", before.get(m), after.get(m))
            for m in months]
    base["months"] = rows
    base["unavailable"] = [r["month"] for r in rows if not r["available"]]
    # 累计影响 = 各月净利润差之和。这就是对**期初留存收益**的影响：
    # 重述区间之后的期初权益，正是被这一串月度净利润差整体抬高/压低的。
    base["cumulative"] = {
        "net_delta": round(sum(r["net_delta"] for r in rows), 2),
        # 资产/负债/权益是时点数，累计影响取**最后一个受影响月**的差额，
        # 逐月相加是错的（会把同一笔差异按月数重复计）
        "assets_delta": rows[-1]["assets_delta"] if rows else 0.0,
        "liabs_delta": rows[-1]["liabs_delta"] if rows else 0.0,
        "equity_delta": rows[-1]["equity_delta"] if rows else 0.0,
    }
    base["changed"] = any(r["changed"] for r in rows)
    return base
