"""识别复核的子进程半边：逐份账单回答「认不认得、认不得**为什么**」（B-54 第二件）。

`core/uploads.identify` 从前跑的是 `import.py identify`，只能
回答「认得出哪个渠道」——认不出时前端只能显示「无法读取」，而用户无从
知道是密码不对、安装包缺件、传错了文件还是传错了月份，「下一步」照样放行。

本模块在**同一个提取子进程**里（密码只活在这里，坑 23/设计约束 3 不变）
对每份文件给出机器可读的原因码，由 `uploads.identify` 翻成产品语言：

  · `ok`               认出来了，且按目标月提取跑通（顺带报月窗口筛掉几笔）
  · `pdf_locked`       PDF 设了打开密码，加密库里**全部**候选都打不开
                       （`statement_pdf` 的 needs_pass + authenticate 判，密码不出进程）
  · `xlsx_unparseable` 表格账单读不了（依赖缺失；截 stderr 那一行）
  · `unsupported`      没有任何解析器认领
  · `parse_failed`     认出来了，但按目标月提取时抛错

认领规则与 `importers.ingestion.identify` 同口径：逐个 importer 问，恰好
一个认领才算；超过 8 MB 的文件提取时直接跳过，这里同样不认。
"""

import contextlib
import io
import json
import os
import sys
import traceback
from pathlib import Path

from importers import month_window
from importers.ingestion import FILE_TOO_LARGE_THRESHOLD as TOO_LARGE, statement_route

XLSX_WARNING = "missing pandas or openpyxl, cannot parse xlsx"


def _name_of(imp):
    try:
        return imp.name
    except Exception:                              # noqa: BLE001
        return f"{type(imp).__module__}.{type(imp).__name__}"


def _quiet(fn, *args):
    """跑一次 importer 调用，把它往 stdout/stderr 打的东西都收进缓冲区
    （stdout 只留给最后那一行 DIAGNOSE 报告）。返回 `(结果, 输出, 异常)`。"""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            return fn(*args), buf.getvalue(), None
    except Exception as exc:                       # noqa: BLE001
        return None, buf.getvalue(), exc


def _exc_brief(exc):
    ""




    first = (str(exc).splitlines() or [""])[0]
    return f"{type(exc).__name__}: {first}"[:200]


def pdf_locked(path, passwords):
    """PDF 要密码、且候选**全部**打不开 → True。打不开文件本身 → None。"""
    try:
        from core.adapters import statement_pdf
        doc = statement_pdf.open(str(path))
    except Exception:                              # noqa: BLE001
        return None
    try:
        if not doc.needs_pass:
            return False
        for pw in passwords or []:
            if doc.authenticate(str(pw)):
                return False
        return True
    finally:
        doc.close()


def diagnose_file(path, registry, config, *, window=None):
    """一份文件的诊断结论（dict，JSON 友好；不含密码，不含账单内容）。"""
    path = Path(path)
    stats = month_window.STATS if window is None else window.stats
    out = {"name": path.name, "recognized": False, "importer": None,
           "channel": None, "code": "unsupported", "log": None,
           "window": None}
    try:
        too_large = path.stat().st_size > TOO_LARGE
    except OSError:
        too_large = False
    if too_large:
        out["log"] = "too_large"
        return out

    logs, hits, raised = [], [], []
    provider = statement_route(path)
    for cid, imp, _ver in registry:
        if getattr(imp, "community_provider", None) != provider:
            continue
        ok, text, exc = _quiet(imp.identify, str(path))
        if text:
            logs.append(text)
        if exc is not None:
            # 识别途中抛错（vendor PdfTableImporter 关键词对上之后才解析抬头，
            # 抬头里的卡号对不上就 AssertionError）：提取时记一条错误、
            # 该文件不认——对用户而言是「认出来了，但读不下去」
            raised.append((cid, imp, exc))
        elif ok:
            hits.append((cid, imp))
    blob = "".join(logs)

    if len(hits) == 1:
        cid, imp = hits[0]
        out.update(recognized=True, importer=_name_of(imp), channel=cid)
        stats.pop(path.name, None)
        ents, text, exc = _quiet(imp.extract, str(path), [])
        if exc is not None:
            out["code"] = "parse_failed"
            out["log"] = _exc_brief(exc)
            asset=getattr(imp,'asset',None)
            if cid=='alipayhk' and isinstance(asset,dict) and asset.get('instance_version')==2:
                from importers.wallet_instances import source_context,WalletSourceError
                context=source_context(asset['account_id'],imp.wallet_reads.registry_rows(imp.root))
                out.update(context)
                detail=str(exc) if isinstance(exc,WalletSourceError) else '这个账户的AlipayHK账单未能完整读取，请核对原始文件后重新识别'
                out['_account_issue']=dict(status='parse_failed',needs_confirmation=True,detail=detail,**context)
            return out
        out["code"] = "ok"
        if provider:
            out["statement_summary"] = imp.statement_summary
        # 留给 main() 的贴合预演（不进 JSON）：辅助单据要看同一批里的账单分录
        out["_entries"] = ents or []
        out["_path"] = str(path)
        wallet_evidence = (imp.wallet_evidence_for(path)
                           if hasattr(imp, "wallet_evidence_for") else ())
        if wallet_evidence:
            out["_wallet_evidence"] = wallet_evidence
        if cid == "alipayhk" and hasattr(imp, "coverage_for"):
            out["_wallet_coverage"] = imp.coverage_for(str(path))
        if getattr(imp, "enrichment", False):
            out["_shot"] = str(path)
            return out
        st = stats.get(path.name)
        if st:
            out["window"] = {**st, "notice": month_window.notice(st) or None}
        return out
    if len(hits) > 1:
        out["log"] = "ambiguous: " + ", ".join(_name_of(i) for _c, i in hits)
        return out
    suffix = path.suffix.lower()
    # 加密在前：打不开的 PDF 谁都读不了，「密码不对」才是根因
    if suffix == ".pdf" and pdf_locked(path, config.get("pdf_passwords")):
        out["code"] = "pdf_locked"
        out["log"] = ("no_candidates" if not config.get("pdf_passwords")
                      else "all_candidates_failed")
        return out
    if raised:
        cid, imp, exc = raised[0]
        out.update(code="parse_failed", channel=cid,
                   log=_exc_brief(exc))
        return out
    if suffix == ".xlsx":
        line = next((ln.strip() for ln in blob.splitlines()
                     if XLSX_WARNING in ln), None)
        if line:
            out["code"] = "xlsx_unparseable"
            out["log"] = line
            return out
    return out


def enrich_preview(files, config, with_report=False, *, root=None, month=...):
    """辅助单据（截图）的识别结论 + 贴合预演，**只算不改**。

    截图的「认出来了」只说明文件名对；读不读得了要真跑一遍 OCR——原因码在
    这里改写：`ocr_unavailable`（这台机器读不了截图）/ `unsupported`（一条
    交易都没读出来，多半不是交易记录页）/ `parse_failed`（图片本身坏了）。
    每张图挂 `enrich: {items, partial, unreadable}`；整批的计数（去重后条数、
    贴上/未配对）作为返回值，由 `main()` 放进顶层 `enrich`。与提取时的贴合
    钩子是**同一套函数**（`importers/enrich.run`），预演与实提数字一致。"""
    from importers import enrich
    shots = [f for f in files if f.get("_shot")]
    evidence = [item for f in files for item in f.get("_wallet_evidence", ())]
    groups = [(f.get("channel"), list(f.get("_entries") or []))
              for f in files if f.get("code") == "ok" and not f.get("_shot")]
    paths = [f["_shot"] for f in shots]
    active = os.environ.get("LEDGER_MONTH") if month is ... else month
    month = enrich.target_month(paths, month=active) if paths else active
    if root is None:
        root = enrich._input_root([f["_path"] for f in files if f.get("_path")])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rep = enrich.run_all(paths, groups, evidence, month,
                             config=config, apply=False,
                             root=root)
    if rep is None:
        return None
    for f in shots:
        st = rep["files"].get(f["name"])
        if st is None:
            continue          # 文件名月份不对：没读，由 uploads 报 period_mismatch
        code = st.get("code") or "parse_failed"
        f["code"] = code
        if code == "ocr_unavailable":
            f["detail"] = st.get("detail")
            f["log"] = st.get("log")
        elif code == "parse_failed":
            f["log"] = st.get("log")
        f["enrich"] = {k: st.get(k, 0) for k in ("items", "partial", "unreadable")} \
            if code in ("ok", "unsupported") else None
    sources = dict(rep["sources"])
    if enrich.shots_mod.CHANNEL in sources:
        sources[enrich.shots_mod.CHANNEL].pop("unmatched_items", None)
    return {**rep,"sources":sources} if with_report else sources


def alipayhk_preview(files, config, paths, *, history_dependencies, root=None, month=...):
    ""
    from importers import alipayhk_reconcile as recon
    selected = [f for f in files if f.get("code") == "ok"]
    groups = [(f.get("channel"), list(f.get("_entries") or [])) for f in selected]
    wallet_coverage = [
        (f["name"], f.get("_wallet_coverage", ())) for f in selected
        if f.get("channel") == "alipayhk"
    ]
    output, report = recon.process(groups, config, recon.target_month(paths, month=month),
                                   history_dependencies=history_dependencies,
                                   root=root if root is not None else recon._root(paths),
                                   wallet_coverage=wallet_coverage)
    if report:
        for f, (_cid, entries) in zip(selected, output):
            f["_entries"] = entries
            if f.get("channel") in {"za", "alipayhk"}:
                f["alipayhk_reconcile"] = {"blocking": report["blocking"],
                                            "code": report["code"],
                                            "counts": report["counts"],
                                            "notice": report["notice"]}
                if report["blocking"]:
                    f.update(code="parse_failed", log=report["notice"])
    return report


def main(argv, registry, config, *, history_dependencies, root=None, month=..., window=None):
    """`python import.py diagnose <文件>...` → stdout 末行 `DIAGNOSE {json}`。"""
    if "_wallet_reads" not in config:
        from core.composition.wallet_imports import wallet_reads
        config = {**config, "_wallet_reads": wallet_reads}
    month = os.environ.get("LEDGER_MONTH") if month is ... else month
    files = []
    for p in argv:
        try:
            files.append(diagnose_file(p, registry, config, window=window))
        except Exception:                          # noqa: BLE001
            files.append({"name": Path(p).name, "recognized": False,
                          "importer": None, "channel": None,
                          "code": "parse_failed", "window": None,
                          "log": traceback.format_exc(limit=1)[-300:]})
    try:
        alipayhk_doc = alipayhk_preview(files, config, argv, history_dependencies=history_dependencies,
                                       root=root, month=month)
    except Exception as exc:                       # noqa: BLE001
        from importers.alipayhk_reconcile import ReconcileError, VERSION
        notice = (exc.notice if isinstance(exc, ReconcileError)
                  else "AlipayHK 核对未完成，请检查相关银行及钱包账单后重新识别")
        alipayhk_doc = {"version": VERSION, "month": month,
                       "mode": "wallet_bank_cash" if getattr(exc,'items',None) else "za_bank_cash", "blocking": True,
                       "code": getattr(exc, "code", "reconcile_failed"),
                       "counts": {}, "items": getattr(exc,'items',[]), "dependencies": {}, "notice": notice}
        for f in files:
            if f.get("channel") in {"za", "alipayhk"}:
                f.update(code="parse_failed", log=_exc_brief(exc),
                         alipayhk_reconcile={k: alipayhk_doc[k] for k in ("blocking", "code", "counts", "notice")})
    try:
        wallet_report = enrich_preview(files, config, with_report=True, root=root, month=month)
        enrich_doc = wallet_report["sources"] if wallet_report is not None else None
    except Exception as exc:                              # noqa: BLE001
        enrich_doc = None
        wallet_report = getattr(exc, "payment_report", None) or {"blocking":True,"issues":[{"source":"payment","status":"parse_failed",
                          "detail":"支付与资金凭证暂时无法核对，请检查原件后重新识别"}]}
        for f in files:
            if f.get("_shot"):
                f.update(code="parse_failed",
                         log=traceback.format_exc(limit=1)[-300:])
    account_issues=[f.pop('_account_issue') for f in files if f.get('_account_issue')]
    if account_issues:
        alipayhk_doc=alipayhk_doc or dict(version=1,month=month,mode='wallet_bank_cash',
                                        blocking=True,code='wallet_source_unproven',counts={},items=[],dependencies={})
        alipayhk_doc['items'].extend(account_issues)
        alipayhk_doc['blocking']=True
        alipayhk_doc.setdefault('notice',account_issues[0]['detail'])
    for f in files:
        f.pop("_entries", None)
        f.pop("_shot", None)
        f.pop("_wallet_evidence", None)
        f.pop("_wallet_coverage", None)
        f.pop("_path", None)
    doc = {"month": month, "files": files}
    from core.domain.payment_reconciliation import build
    doc["payment_reconciliation"] = build(wallet_report,alipayhk_doc)
    if enrich_doc is not None:
        doc["enrich"] = enrich_doc
    if alipayhk_doc is not None:
        doc["alipayhk_reconcile"] = alipayhk_doc
    sys.stdout.write("DIAGNOSE " + json.dumps(doc, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0
