"""Owned month evidence for state, period and workflow consumers.

Shared source/file/YAML reads reuse only a protected request scope. The
assembled observations are not a filesystem transaction or a write ticket;
operational posting checks are rebuilt and writers revalidate independently.
Legacy digest/queue evidence has one implementation here, exposed through
month_state compatibility imports. This module does not construct workflow.
"""
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month
from core.contracts.storage_values import ReadChangedError

import re
from pathlib import Path

from core.contracts import operation_paths
from core.application import saved_review
from core.domain import review_decisions
from dataclasses import dataclass
from typing import TYPE_CHECKING
from core import month_activity
from core.source_input_changes import _manifest_seqs, adopted_inputs_changed, input_changes, last_extract_seq
from core.source_input_snapshot import (
    _TRANSIENT_SUFFIXES, _input_snapshot, _observed_input_snapshot,
    format_extract_trailer, input_snapshot, inputs_digest, review_input_snapshot, uploaded_source_snapshot,
)
from core.contracts.period import MONTH_KEY_RE as MONTH_RE, calendar_at
from core.contracts.month_files import LEDGER_DIGEST
from datetime import date


if TYPE_CHECKING:
    from core.source_status import SourceReadSnapshot
    from core.application.ports.month_read_files import MonthFileFacts

STAGE_LABELS = {
    "extract": "运行识别",
    "apply": "运行入账",
    "close": "运行结账",
    # book = apply→close 两步一气呵成。旧文案「结账出报表」把**并账**整个
    # 吞了：用户点它之前账单还没进账本，点完既入了账又出了表。按钮说的是
    # 它要做的两件事，缺一件就等于让人在不知道自己在批准什么的情况下批准。
    "book": "入账并出报表",
    "all": "重新入账并重出报表",
}













# 「这个月出过表」的哨兵：旧三份仍各自成立，新摘要不改变旧报表判据。


def ledger_digest(root, month, *, queries):
    ""

    return queries.month_digest(root, month)



















#: 文件名以这些结尾的不是账单：上传中途的临时件（`core/uploads.py` 原子写）


#: stale 三元组 `why` 的取值域（契约 GET /api/months/<month>），产品语言
WHY_EXTRACT = "账单有变动"
WHY_APPLY_EXTRACT = "识别结果有更新"
WHY_APPLY_INCOMPLETE = "上次入账未完成"
WHY_APPLY_DECISIONS = "确认有改动"
WHY_APPLY_OVERRIDES = "有改判待生效"
WHY_APPLY_INVESTMENT = "购股资金确认待入账"
WHY_CLOSE_POLICY = "会计政策已变更"
WHY_CLOSE_LEDGER = "账本已变动"


def _first_closeable_month(root, *, month_reads, policy_files):
    """账本序列之首：genesis 基线月起 known_months 里最早的一个。

    与 current_month() 共用同一条 floor 逻辑（早于基线月的目录不是待办，
    见 _ledger_first_month），但这里不找「第一个未结账」，就要**序列里
    真正的第一个月**——首次结账提醒只在这个月出现一次，不是每个未结账
    月都出现。
    """
    root = Path(root)
    months = month_reads.known_months(root)
    if not months:
        return month_reads.first_reporting_month(root)
    floor = _ledger_first_month(root, policy_files=policy_files)
    cand = [m for m in months if not floor or m >= floor] or months
    return cand[0] if cand else None


def _first_close_hint(root, month, state, *, queries):
    """决定 5（两段式期初建账）落地：首次结账前提醒补录存量资产。

    非 null 仅当：①该月是账本最早可结月 ②尚未结账。其余月恒 null——
    提醒只在账本的第一个结账关口出现一次，过了这一步就不再打扰。
    纯提醒不判优先级/不拦操作，前端可跳过，跳过与否由前端自己记账
    （本函数每次都按当前文件状态重新判定，不落任何「已提醒过」标记）。
    """
    if state == "closed":
        return None
    root = Path(root)
    if _first_closeable_month(root, month_reads=queries.month_reads, policy_files=queries.report_files.policy_files) != month:
        return None

    durables_count = len(queries.report_files.ledger_assets(root))

    from core.application import account_booking as booking
    mark_key = booking.MARK_OPENING_IN.split("（")[0]
    op = root / "opening.bean"
    has_opening = False
    if op.exists():
        text = op.read_text(encoding="utf-8")
        m = re.search(re.escape(mark_key) + r"[^\n]*\n(.*?)"
                      + re.escape(booking.MARK_OPENING_OUT), text, re.S)
        has_opening = bool(m and m.group(1).strip())

    return {
        "is_first_close": True,
        "durables_count": durables_count,
        "has_opening": has_opening,
    }


def _next_month(m):
    y, mo = int(m[:4]), int(m[5:7])
    return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}"


def _ledger_first_month(root, *, policy_files):
    ""





    try:
        g = policy_files.amendments(root)
        return (g["genesis"] or {}).get("month")
    except (CorrectionError, ReadChangedError):
        raise
    except Exception:
        return None


@dataclass(frozen=True)
class MonthFacts:
    files: "MonthFileFacts"
    sources: "SourceReadSnapshot"
    inputs: dict
    unconfirmed_balances: list[str]
    requires_preview: bool
    has_posted: bool
    posting_issue: dict | None
    identity_rechecks: list[dict]


def collect(root, month, as_of=None, *, queries):
    """Compose owned observations for one projection.

    File/source/YAML inputs share the protected request lifetime, while derived
    posting checks are recomputed: apply-pending/run/publish/lease observations
    must not become cached permissions. This is not a filesystem transaction.
    """
    root = Path(root).resolve()
    correction_month(month)
    today = calendar_at(month, date.today() if as_of is None else as_of)["today"]
    from core import source_status
    sources = source_status.read_snapshot(root, month, as_of=today, queries=queries)
    files = queries.month_reads.read_files(root, month, today)
    return _collect(files, sources, queries=queries)


def _collect(files, sources, *, queries):
    month = files.month
    root = files.root
    month_reads = queries.month_reads
    qp = operation_paths.queue_path(root, month)
    extracted = root / "ledger" / f"extracted-{month}.bean"
    from core.source_review import notices
    pending_apply = queries.pending_apply_months(root)
    recovering = month in pending_apply
    dependencies_changed = sources.changed_dependencies

    imports = list(files.files)
    data = saved_review.saved_queue(root, month)
    from core.application.month_qualification import check_review
    from core.application.durable_pricing import posting_due
    link_conflict = next((item for item in sources.directory["completeness"]["blockers"]
                          if item["code"] == "n26_transfer_link_conflict"), None)
    review = check_review(data, root=None if pending_apply or link_conflict else root,
                          refund_files=queries.refund_files, identify=not pending_apply)
    unresolved = review.unresolved
    valuation_posting_due = not link_conflict and posting_due(root, month, data, queries=queries, exclude_prepaid=True)
    pending_bal = review_decisions.pending_balances(data)

    mark_key = f";; >>> auto-import {month}"
    marker_present = files.marker_present
    block_filled = files.block_filled
    # 月文件非空却没有自动块标记 = 手工维护，close_month apply 会拒绝写入
    blocked_manual = files.blocked_manual
    posted_manual_month = (blocked_manual and month_reads.month_in_main(root, month)
                           and bool(month_reads.manual_accounts(root, month)))

    reports_ok = files.reports_ok
    closed_now = files.closed

    # ── stale 三元组（F-78 ③）：每一步只报**本步的直接原因**──────────
    # ① 识别：账单资料 vs 提取产物上次消费的输入快照（内容判据）
    chg = input_changes(root, month, extracted, is_closed=queries.month_reads.is_closed, source_reads=queries.source_reads, source_context=(sources.index, dependencies_changed))
    ex_flag = adopted_inputs_changed(chg, sources.rows)
    ex_why = ((chg.get("version_changes") or {}).get("why") if chg.get("version_changes") else
              "辅助核对依据有变动" if chg.get("scoped_dependencies_changed") or chg.get("funding_dependencies_changed") or (chg.get("wallet_dependencies_changed") and chg.get("alipayhk_dependencies_changed"))
              else "钱包辅助描述依据有变动" if chg.get("wallet_dependencies_changed")
              else "AlipayHK 核对依据有变动" if chg.get("dependencies_changed") else WHY_EXTRACT)
    stale_extract = {"flag": ex_flag, "why": ex_why if ex_flag else None,
                     "basis": chg["basis"],
                     "changes": {k: chg[k] for k in ("added", "removed",
                                                     "replaced")}}
    # ② 入账：块已有内容时，识别结果/确认/改判 vs 并账戳
    ap = (month_reads.apply_changes(root, month, data) if block_filled or recovering else
          {"basis": None, "extract_changed": False,
           "decisions_changed": False, "overrides_changed": False})
    ap_why = (WHY_APPLY_INCOMPLETE if ap["basis"] == "incomplete" else
              WHY_APPLY_EXTRACT if ap["extract_changed"] else
              WHY_APPLY_DECISIONS if ap["decisions_changed"] else
              WHY_APPLY_OVERRIDES if ap["overrides_changed"] else None)
    posting_issue = month_reads.posting_issue(root, month, changes=ap)
    if not ap_why and (posting_issue or {}).get("code") == "investment_funding_posting_required":
        ap_why = WHY_APPLY_INVESTMENT
    stale_apply = {"flag": ap_why is not None, "why": ap_why,
                   "basis": ap["basis"]}
    # 队列在并账之后又被改过 → 需要重跑 apply（旧字段，口径同上：内容戳
    # 优先，纪元前的块退回 mtime）
    stale_queue = bool(ap["decisions_changed"] or ap["overrides_changed"])
    # ③ 出表：账本或口径比报表新 → 交付件落后于看板
    #
    # 监视名单必须含 config/policy.yaml 与三个自动生成的 .bean：
    # 「改政策 → 重跑月末脚本 → depreciation/fairvalue/fxreval.bean 被重写」
    # 这条路径不碰 main.bean 的 mtime，漏掉它们的话已结账月的标记永远不亮，
    # 用户会以为交付件还对得上。
    close_why = None
    if reports_ok and not pending_apply:
        rdir = root / "reports" / month
        newest_report = month_reads.newest_report_mtime(root, month)
        # （旧①「新账单未入账」——账单 mtime 比月文件新——退役：账单变动
        #   归 stale.extract（内容判据），识别了还没重新入账归 stale.apply
        #   的 extract_changed，见下方旧字段的派生）
        # ② 政策：按**该月生效值的内容摘要**比对（出表时写在
        #    reports/<月>/.policy.digest），不看文件 mtime——净零变更
        #    （改过去又改回来）和 0 期受影响的技术参数不该逼人重出报表。
        #    旧报表没有摘要哨兵时退回 mtime 判断。
        policy_stale = False
        sidecar = rdir / ".policy.digest"
        try:
            from core.domain.policy_rules import effective_digest

            cur = effective_digest(month,*queries.report_files.policy_files.pair(root))
            if sidecar.exists():
                text = sidecar.read_text(encoding="utf-8").strip()
                if text.startswith("v2:"):
                    # v2：政策摘要 + 逐件折旧口径摘要（台账页的估计变更
                    # 也是口径变更，按内容比对、净零不误报）
                    lines = text.splitlines()
                    pol_d = lines[1].strip() if len(lines) > 1 else ""
                    dur_d = lines[2].strip() if len(lines) > 2 else ""
                    current_estimates = queries.report_files.estimates_digest(root, month)
                    estimates_changed = dur_d != current_estimates
                    if estimates_changed and (edition := month_reads.formal_archive(root, month)):
                        from core.contracts.archive_paths import inputs_root
                        frozen = inputs_root(root, month, edition)
                        estimates_changed = queries.report_files.estimates_digest(frozen, month) != current_estimates
                    policy_stale = pol_d != cur or estimates_changed
                else:
                    policy_stale = text != cur
            else:
                policy_stale = any(
                    month_reads.input_mtime(root, r) > newest_report
                    for r in ("config/policy.yaml", "config/policy-changes.yaml"))
        except (CorrectionError, ReadChangedError):
            raise
        except Exception:
            policy_stale = False
        # ③ 行情：prices.bean 也按**内容摘要**比对（出表时写在
        #    reports/<月>/.prices.digest），只看日期 ≤ 该月月末的价格行。
        #    fetch_prices 天天追加未来日期的行情行会顶起 mtime，纯 mtime
        #    判会让每个已结账月永久亮「账本已变动」——见 prices_digest()。
        #    旁文件不存在（老报表）时退回 mtime，与政策支线同一条退路。
        prices_sidecar = rdir / ".prices.digest"
        if prices_sidecar.exists():
            try:
                prices_stale = (prices_sidecar.read_text(encoding="utf-8").strip()
                                != month_reads.prices_digest(root, month))
            except OSError:
                prices_stale = False
        else:
            prices_stale = month_reads.input_mtime(root, "prices.bean") > newest_report
        # ④ 主账本文件：main.bean 同样按**内容/日期感知**的摘要比对
        #    （出表时写在 reports/<月>/.main.digest）。新月第一笔会往
        #    include 链追加一行，纯 mtime 判会让上一个已结账月当场误亮
        #    ——见 main_digest()（坑 134）。旁文件不存在时退回 mtime，
        #    与政策/行情两条支线同一条退路。
        main_sidecar = rdir / ".main.digest"
        if main_sidecar.exists():
            try:
                main_stale = (main_sidecar.read_text(encoding="utf-8").strip()
                              != month_reads.main_digest(root, month))
            except OSError:
                main_stale = False
        else:
            main_stale = month_reads.input_mtime(root, "main.bean") > newest_report
        # durables.yaml 不在这份名单里：逐件折旧口径归上面的摘要比对，
        # 归因「会计政策已变更」——纯 mtime 会把登记新资产也标成账本漂移
        # prices.bean / main.bean 也不在：它们归上面的内容摘要比对，
        # 归因同为「账本已变动」
        ledger_sidecar = rdir / LEDGER_DIGEST
        if ledger_sidecar.exists():
            try:
                ledger_stale = (ledger_sidecar.read_text(encoding="utf-8").strip()
                                != ledger_digest(root, month, queries=queries))
            except Exception:
                # 无法读取当前有效事实时不能声称报表仍与账本一致。
                ledger_stale = True
        else:
            # 旧报表无此基准，保留原月文件/三个计量件 mtime 退路。
            ledger_rel = ("ledger/depreciation.bean", "ledger/fairvalue.bean",
                          "ledger/fxreval.bean")
            ledger_stale = (any(month_reads.input_mtime(root, r) > newest_report for r in ledger_rel)
                            or month_reads.input_mtime(root, month_reads.month_path(root, month)) > newest_report)
        if policy_stale:
            close_why = WHY_CLOSE_POLICY
        elif prices_stale or main_stale or ledger_stale:
            close_why = WHY_CLOSE_LEDGER
    stale_close = {"flag": close_why is not None, "why": close_why}
    stale = {"extract": stale_extract, "apply": stale_apply,
             "close": stale_close}

    # 旧字段 `flags.stale_reports/stale_reason`（已结账月「交付件落后于
    # 看板」）**由三元组派生**，不再自己判——两份判据迟早说两套话：
    # 账单有变动 / 识别了还没重新入账 → 「有新账单未入账」；其余取出表那一项
    stale_reports, stale_reason = False, None
    if reports_ok:
        if ex_flag or ap["extract_changed"]:
            stale_reports, stale_reason = True, "有新账单未入账"
        elif close_why:
            stale_reports, stale_reason = True, close_why

    # ── 判定（先判已结账，手工月份才不会被误报）────────────────
    prepaid_due = (not pending_apply and month_activity.prepaid_activity(root, month, queries=queries))
    if closed_now:
        state = "closed"
    elif recovering:
        state = "extracted" if unresolved else "reviewed"
    elif block_filled:
        # 并过账、之后又有改动：还有待确认项就是「待确认」（入账会被
        # 闸拒），确认齐了才是「待入账」
        if stale_apply["flag"]:
            state = "extracted" if unresolved else "reviewed"
        else:
            state = "applied"
    elif not imports:
        state = "applied" if posted_manual_month or month_activity.manual_activity(root, month, queries=queries) or (not pending_apply and month_activity.effective_source_activity(root, month, queries=queries)) else "empty"
    elif not extracted.exists() or not qp.exists():
        state = "collecting"
    elif unresolved:
        state = "extracted"
    else:
        state = "reviewed"

    rec = review_decisions.reconcile_of(data)
    directory = sources.directory
    source_state = directory["completeness"]
    result = {
        "month": month,
        "source_completeness": source_state,
        "correction_notices": ([dict(code=link_conflict["code"], detail=link_conflict["detail"], href=f"/app/month/{month}")]
                               if link_conflict else [] if pending_apply else notices(root, month, queries=queries)),
        "state": state,
        "counts": {
            "files": len(imports),
            "items": len(data.get("items") or []),
            **review.counts(),
            **({"prepaid_due": True} if prepaid_due else {}),
            "valuation_posting_due": valuation_posting_due,
            "pending_balances": len(pending_bal),
        },
        "flags": {
            "blocked_manual": blocked_manual,
            "stale_queue": stale_queue,
            "stale_reports": stale_reports,
            "stale_reason": stale_reason,
        },
        "stale": stale,
        # 最近一次重提取的对账计数（队列 `reconcile` 节的摘要；没有为 null）
        "reconcile": dict(rec.get("summary") or {}) if rec else None,
        "files": imports,
        "pending_balances": pending_bal,
        "first_close_hint": _first_close_hint(root, month, state, queries=queries),
    }
    if sources.reconciliation and (sources.reconciliation.get("accounts") or sources.reconciliation.get("manual_csv_pending")):
        result["account_reconciliation"] = sources.reconciliation

    from core import correction_legacy, balance_verification
    pending = correction_legacy.legacy_pending(root, [month], queries=queries) if not files.closed and files.issued else []
    requires_preview = bool(pending and not correction_legacy.only_first_formal_quotes(root, month, pending, queries=queries))
    unconfirmed = balance_verification.unconfirmed(root, month, data, find_archive=month_reads.formal_archive, phase=month_reads.calendar_period(month))
    has_posted = (files.issued or state == "applied" or posted_manual_month or month_activity.manual_activity(root, month, queries=queries)
                  or (files.block_filled and not recovering))
    return MonthFacts(files, sources, result, unconfirmed, requires_preview,
                      has_posted, posting_issue, review.rechecks)
