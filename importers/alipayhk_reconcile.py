"""ZA cash is authoritative; AlipayHK statements supply event evidence only.

``reconcile`` is pure. The hook and diagnosis adapters use the same function.
No wallet amount, event date or serial replaces a bank cash leg or its identity.
"""

import hashlib
from core.domain.source_diagnostics import alipayhk_summary as summary_line
from core.contracts.source_formats import alipayhk_report_name, wallet_filename
import json
import os
import re
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

from core.journal.core import data

from importers import month_window

from core.adapters.alipayhk_history_files import prior_legacy_wallet_paths as prior_wallet_paths
from core.domain.alipayhk_matching import (
    MAX_LAG_DAYS, is_alipay, merchant_key, _cash, _source, _fact,
    _report_item_key, merchant_conflict, _refund, _identity, _attach,
)
from importers.source_target import target_month
from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["alipayhk_reconcile"]
REPORT_ENV = "LEDGER_ALIPAYHK_REPORT"
UNCATEGORIZED = {"Expenses:Uncategorized", "Income:Uncategorized"}


class ReconcileError(ValueError):
    def __init__(self, code, notice,items=None):
        super().__init__(notice)
        self.code, self.notice = code, notice
        self.items=items or []


def bank_mode(config):
    cfg = config.get("importers", {})
    funding = cfg.get("alipayhk", {}).get("funding_account")
    return bool(funding and funding == cfg.get("za", {}).get("account"))


def _coverage_gap(coverage, bank, account):
    """Only claim a gap when no statement covers any eligible event date."""
    start = bank.date - timedelta(days=MAX_LAG_DAYS)
    end = bank.date if _cash(bank, account).number > 0 else bank.date + timedelta(days=MAX_LAG_DAYS)
    return bool(coverage and all(right < start or left > end
                                 for left, right in coverage))


def reconcile(groups, config, month, *, prior_refunds=(), wallet_coverage=()):
    ""






    if not bank_mode(config):
        return groups, None
    account = config["importers"]["za"]["account"]
    active = any(cid in {"za", "alipayhk"} for cid, _ in groups)
    if not active:
        return groups, None
    report = {"version": VERSION, "month": month, "mode": "za_bank_cash",
              "blocking": False, "code": "ok", "counts": {}, "items": [], "dependencies": {}}
    if not month:
        report.update(blocking=True, code="target_month_required")
        report["notice"] = "众安出资模式需要指定账单月份，请按月重新识别"
        return groups, report
    coverage = [{"file": name, "from": left.isoformat(), "to": right.isoformat()}
                for name, intervals in sorted(wallet_coverage)
                for left, right in intervals]
    if coverage:
        report["wallet_coverage"] = coverage
    covered_intervals = ([interval for _, intervals in wallet_coverage for interval in intervals]
                         if all(intervals for _, intervals in wallet_coverage) else [])
    start, end = month_window.window(month)
    wallets, banks, bank_present = [], [], False
    for gi, (cid, entries) in enumerate(groups):
        for ei, entry in enumerate(entries):
            cash = _cash(entry, account)
            if cid == "za":
                if ((cash and start <= entry.date < end)
                        or (isinstance(entry, data.Balance)
                            and entry.account == account and entry.date == end)):
                    bank_present = True
                if (cash and start <= entry.date < end and is_alipay(entry.narration)
                        and not (entry.meta or {}).get('wallet_source_account_id')):
                    banks.append((gi, ei, entry))
            if cid == "alipayhk" and cash and start <= entry.date < end:
                wallets.append(entry)
    # Only prior refunds which can settle in this month enter matching. Future
    # events and old purchases are never read into the current cash population.
    for entry in prior_refunds:
        if (_cash(entry, account) and _refund(entry)
                and start - timedelta(days=MAX_LAG_DAYS) <= entry.date < start):
            wallets.append(entry)
    wallets = list({_identity(e, account): e for e in wallets}.values())
    if not bank_present:
        report.update(blocking=True, code="bank_source_missing")
        report["notice"] = "AlipayHK 由众安出资：缺少本月可读的众安银行账单，请补充后重新识别"
        return groups, report

    def compatible(w, b):
        a, c = _cash(w, account), _cash(b, account)
        return (a.currency == c.currency and a.number * c.number > 0
                and (not _refund(w) or b.date >= w.date))

    exact, merchant_rejected = {}, {}
    for wi, w in enumerate(wallets):
        amount_candidates = [bi for bi, (_, _, b) in enumerate(banks)
                     if compatible(w, b) and _cash(w, account) == _cash(b, account)
                     and abs((b.date - w.date).days) <= MAX_LAG_DAYS]
        exact[wi] = [bi for bi in amount_candidates if not merchant_conflict(w, banks[bi][2])]
        if amount_candidates and not exact[wi]:
            merchant_rejected[wi] = amount_candidates
    reverse = Counter(bi for candidates in exact.values() for bi in candidates)
    pairs = {wi: (bis[0], "matched") for wi, bis in exact.items()
             if len(bis) == 1 and reverse[bis[0]] == 1}
    used = {bi for bi, _ in pairs.values()}
    conflicts = {}
    for wi, w in enumerate(wallets):
        if wi in pairs or exact[wi] or wi in merchant_rejected:
            continue
        key = merchant_key(w.payee)
        conflicts[wi] = [bi for bi, (_, _, b) in enumerate(banks)
                         if bi not in used and not reverse[bi]
                         and compatible(w, b) and w.date == b.date and key
                         and key == merchant_key(b.narration, bank=True)]
    reverse_conflicts = Counter(bi for candidates in conflicts.values() for bi in candidates)
    for wi, bis in conflicts.items():
        if len(bis) == 1 and reverse_conflicts[bis[0]] == 1:
            pairs[wi] = (bis[0], "amount_conflict")
    used = {bi for bi, _ in pairs.values()}
    output = [(cid, list(entries)) for cid, entries in groups]
    for wi, w in enumerate(wallets):
        fact = {"wallet": _fact(w, account)}
        if wi in pairs:
            bi, status = pairs[wi]
            gi, ei, b = banks[bi]
            output[gi][1][ei] = _attach(b, w, account, status)
            fact.update(status=status, bank=_fact(b, account),
                        needs_confirmation=status == "amount_conflict")
            if status == "amount_conflict":
                fact.update(code="amount_conflict", detail="钱包记录与银行扣款的金额不同，资金金额以银行实际扣款为准",
                            required_evidence=["钱包交易详情与银行原始扣款金额，含折扣、费用或调整明细"])
        else:
            ambiguous = bool(exact.get(wi) or conflicts.get(wi))
            status = ("merchant_conflict" if wi in merchant_rejected else
                      "ambiguous" if ambiguous else
                      "refund_pending" if _refund(w) else "wallet_unmatched")
            # Prior evidence unrelated to this month's receipts is not a new
            # pending task; it belongs to the original month's report.
            if w.date < start and not ambiguous:
                continue
            fact.update(status=status, needs_confirmation=True)
            rejected = merchant_rejected.get(wi, ())
            candidates = rejected or exact.get(wi) or conflicts.get(wi, ())
            fact["code"] = status
            fact["detail"] = (
                "同额银行流水的商户名称与钱包记录不一致" if rejected else
                "钱包记录对应多个可能的银行候选，仍需独立凭据" if ambiguous else
                "钱包显示退款，尚无唯一对应的银行入账凭据" if _refund(w) else
                "尚无日期、金额、币种和方向一致的银行出资凭据"
            )
            fact["evidence"] = {"candidates": [
                {"side": "bank", "fact": _fact(banks[bi][2], account),
                 "differences": ["银行与钱包的商户名称不一致"] if rejected else
                                ["两侧金额不同"] if not exact.get(wi) else []}
                for bi in candidates
            ]}
            fact["required_evidence"] = (
                ["能区分银行候选的交易参考号或订单详情"] if candidates else
                ["出资银行实际入账的退款流水"] if _refund(w) else
                ["能核对日期、原币金额和商户的出资银行流水"]
            )
        report["items"].append(fact)
    for bi, (gi, ei, bank) in enumerate(banks):
        if bi in used:
            continue
        meta = dict(bank.meta or {})
        meta["alipayhk_status"] = "bank_unmatched"
        output[gi][1][ei] = bank._replace(
            meta=meta, tags=set(bank.tags or ()) | {"confirmation-needed"})
        candidates = []
        qualified = False
        for wi, w in enumerate(wallets):
            if bi in merchant_rejected.get(wi, ()):
                differences = ["银行与钱包的商户名称不一致"]
            elif bi in exact[wi]:
                differences = []
                qualified = True
            elif bi in conflicts.get(wi, ()):
                differences = ["两侧金额不同"]
                qualified = True
            else:
                continue
            candidates.append({"side": "wallet", "fact": _fact(w, account),
                               "differences": differences})
        # An unbounded document could cover this date even if its parser
        # returned no matching row. Require a declared interval for each.
        gap = not candidates and _coverage_gap(covered_intervals, bank, account)
        required = (["能区分候选的交易参考号或订单详情"] if candidates else
                    [f"重新导出 {start:%Y-%m-%d} 至 {end - timedelta(days=1):%Y-%m-%d} "
                     "全部类型的 AlipayHK 交易记录证明"] if gap else
                    ["与银行流水对应的 AlipayHK 交易详情，需列出日期、金额和商户"])
        code = ("wallet_coverage_gap" if gap else "ambiguous" if qualified else
                "merchant_conflict" if candidates else
                "wallet_refund_missing" if _refund(bank) else "wallet_missing_evidence")
        detail = ("钱包证明的声明区间未覆盖这笔众安流水的结算窗口" if gap else
                  "银行流水没有唯一成立的钱包候选" if qualified else
                  "同额钱包记录的商户与银行流水不一致" if candidates else
                  "银行退款到账，缺少对应的 AlipayHK 退款记录" if _refund(bank) else
                  "已上传的钱包记录没有这笔银行扣款的对应凭据")
        report["items"].append({"status": "bank_unmatched", "code": code, "detail": detail,
                                "bank": _fact(bank, account), "needs_confirmation": True,
                                "evidence": {"candidates": candidates}, "required_evidence": required,
                                **({"coverage": coverage} if gap else {})})
    for cid, entries in output:
        if cid == "alipayhk":
            # Suppress only this configured bank's wallet cash candidates.
            entries[:] = [e for e in entries if not _cash(e, account)]
    # Diagnose retains PDF order; beangulp sorts extracted transactions by date.
    # Sort only the completed report, before counts inherit its status order.
    for item in report["items"]:
        if "candidates" in item.get("evidence", {}):
            item["evidence"]["candidates"].sort(key=lambda candidate: _report_item_key(
                {candidate["side"]: candidate["fact"]}))
    report["items"].sort(key=_report_item_key)
    report["counts"] = dict(Counter(i["status"] for i in report["items"]))
    report["notice"] = summary_line(report)
    return output, report


def _root(paths):
    explicit = os.environ.get("LEDGER_ROOT")
    if explicit:
        return Path(explicit)
    roots = {Path(p).resolve().parents[2] for p in paths
             if Path(p).resolve().parent.parent.name == "imports"}
    return next(iter(roots)) if len(roots) == 1 else None


def process(groups, config, month, *, history_dependencies, root=None, allow_missing_funding=False,
            wallet_coverage=()):
    """Shared I/O adapter used by extraction and diagnose, including history."""
    from importers import wallet_instances
    try:
        groups,wallet_report=wallet_instances.reconcile_new_funding(groups,config,month,root,allow_missing_funding=allow_missing_funding)
    except ValueError as e:
        raise ReconcileError('wallet_funding_unproven',str(e),getattr(e,'items',None)) from None
    prior = []
    dependencies = {}
    if (bank_mode(config) and month and root
            and any(cid in {"za", "alipayhk"} for cid, _ in groups)):
        from importers.alipayhk import Importer
        imp = Importer(config)  # deliberately unwrapped: evidence, not cash
        dependencies = history_dependencies(root, month)
        for path in prior_wallet_paths(root, month):
            try:
                if not imp.identify(str(path)):
                    raise ValueError("unrecognized")
                prior.extend(e for e in imp.extract(str(path)) if _refund(e))
            except Exception as exc:
                raise ReconcileError("history_unreadable",
                    "前月 AlipayHK 退款证据读不了，请到前月补传原始钱包账单，再重新识别本月") from exc
    # New instance events have already been proved against their own funding
    # source. Their now-empty event group is not a legacy wallet cash input.
    new_context=any(a['channel']=='alipayhk' for a in config["_wallet_reads"].instances(root))
    legacy_groups=[('wallet_instances' if cid=='alipayhk' and new_context
                    and not any((getattr(e,'meta',None) or {}).get('source_instance_version')!=2 for e in entries)
                    else cid,entries) for cid,entries in groups]
    output, report = reconcile(legacy_groups, config, month, prior_refunds=prior,
                               wallet_coverage=[(name, intervals) for name, intervals in wallet_coverage
                                                if not wallet_filename(name)])
    output=[(groups[i][0],entries) for i,(_cid,entries) in enumerate(output)]
    if wallet_report:
        if report:
            report['items'].extend(wallet_report['items'])
            report['counts']=dict(Counter(i['status'] for i in report['items']))
            report['notice']=summary_line(report)
            report['mode']='wallet_bank_cash'
            report['notice']=report['notice'].replace('众安银行','出资银行')
        else:
            report=wallet_report
    if report is not None:
        if wallet_report:
            dependencies=history_dependencies(root,month)
        report["dependencies"] = dependencies


    if report and not report["blocking"]:
        from importers.rules import classify
        for cid, entries in output:
            for i, entry in enumerate(entries):
                if not isinstance(entry, data.Transaction) or not (entry.meta or {}).get("alipayhk_source"):
                    continue
                postings = []
                for p in entry.postings:
                    if p.account in UNCATEGORIZED:
                        default = "Expenses:Uncategorized" if _refund(entry) else p.account
                        p = p._replace(account=classify(config, entry.narration, entry.payee,
                                                       default, month=entry.date.strftime("%Y-%m"), txn=entry))
                    postings.append(p)
                entries[i] = entry._replace(postings=postings)
    return output, report


def write_report(report, *, path=...):
    path = os.environ.get(REPORT_ENV) if path is ... else path
    if path:
        Path(path).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


from core.adapters.review_report_file import alipayhk_report as read_report


def report_path(root, month):
    return Path(root) / alipayhk_report_name(month)


def make_hook(config, registry, *, history_dependencies, allow_missing_funding=False,
              root=None, month=..., report_path=..., collect=None):
    cid_of = {id(imp): cid for cid, imp, _version in registry}

    def emit(report):
        if collect is not None:
            collect(report)
        write_report(report, path=report_path)

    def hook(extracted, existing_entries):
        paths = [fn for fn, _entries, _acct, _imp in extracted]
        groups = [(cid_of.get(id(imp)), entries) for _fn, entries, _acct, imp in extracted]
        wallet_coverage = [
            (Path(fn).name, imp.coverage_for(fn) if hasattr(imp, "coverage_for") else ())
            for fn, _entries, _acct, imp in extracted
            if cid_of.get(id(imp)) == "alipayhk"
        ]
        target = target_month(paths, month=month)
        try:
            output, report = process(groups, config, target, history_dependencies=history_dependencies,
                                     root=root if root is not None else _root(paths),
                                     allow_missing_funding=allow_missing_funding,
                                     wallet_coverage=wallet_coverage)
        except ReconcileError as exc:
            emit({"version": VERSION, "month": target, "mode": "wallet_bank_cash" if exc.items else "za_bank_cash",
                          "blocking": True, "code": exc.code, "counts": {}, "items": exc.items,
                          "dependencies": {}, "notice": exc.notice})
            raise
        emit(report)
        if report:
            print(summary_line(report), file=sys.stderr)
            if report["blocking"]:
                raise ValueError(report["notice"])
        return [(fn, output[i][1], account, imp)
                for i, (fn, _entries, account, imp) in enumerate(extracted)]

    return hook
