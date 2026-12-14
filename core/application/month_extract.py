""
import json
import tempfile
from pathlib import Path

from core.application import channel_catalogue as channels_mod
from core.source_input_snapshot import input_snapshot
from core.application import scoped_sources
from core.application.ports.source_candidate import StageSourceCandidate
from core.application.ports.source_reads import SourceReads
from core.application.month_inputs import API_SECRETS
from core.application.month_review import (meaningful_enrichment, prior_extract_state, queue_path,
                                           reconcile_line, window_notices)
from core.contracts.errors import CloseError
from core.contracts.source_formats import API_FILES, wise_statement_period


def cleanup_stale_secret_copies(root, month, *, log, credential_delivery):
    removed = credential_delivery.remove_stale_source_copies(root,month)
    if removed:
        log.debug(f"·· 清扫上次崩溃遗留的凭据副本：{', '.join(removed)}"
              "（内容与 config/secrets/ 一致，判定为我方副本）")
    return removed


def activate_api_sources(root, month, *, log, credential_delivery):
    copied = credential_delivery.activate_source_copies(root,month)
    if copied:
        log.debug(f"·· 激活 API 渠道 {', '.join(p.stem for p in copied)}")
    return copied


def deactivate_api_sources(copied):
    from core.application.credential_management import deactivate_source_copies

    deactivate_source_copies(copied)


def bill_inputs(root, month):
    """当月目录里的待识别输入：`(账单文件名[], 在线渠道凭据名[])`。

    只服务于日志阶段行的计数（「识别 8 份账单…」「识别完成：8 份可读」）。
    隐藏文件（上传清单 `.uploads.yaml` 等）不是账单；API 凭据副本是「在线
    渠道」，与账单文件分开数——用户上传的是文件，不知道凭据这回事。
    """
    src = root / "imports" / month
    names = sorted(p.name for p in src.iterdir()
                   if p.is_file() and not p.name.startswith("."))
    return ([n for n in names if n not in API_SECRETS],
            [n for n in names if n in API_SECRETS])


def extract(root, month, scope=None, *, log, archive_extract, supported, run_id, source_job, publication_lock, publish_sources, diagnose,
            month_reads, review_files, source_reads: SourceReads, stage_candidate: StageSourceCandidate, credential_delivery, refund_files):
    from core import source_catalogue
    from core.contracts.errors import CorrectionError
    from core.periods import calendar_period

    observed_on = calendar_period(month)["today"]
    try:
        current = source_reads.read_index(root, month)
        if current and current["version"] == 2 and not supported:
            raise CloseError("当前平台尚不能更新本期新版来源身份，已保留现有识别结果。")
        if scope is None and current is None:
            return _legacy_extract(root, month, source_job=source_job, observed_on=observed_on,
                                   publication_lock=publication_lock, publish_sources=publish_sources, diagnose=diagnose,
                                   month_reads=month_reads, review_files=review_files, source_reads=source_reads,
                                   stage_candidate=stage_candidate,credential_delivery=credential_delivery, log=log, archive_extract=archive_extract,refund_files=refund_files)
        if scope is None:
            rows, revision, _ = source_catalogue.catalogue(root, month, identify_workspace=source_reads.workspace_key, reads=source_reads)
            scope = {"source_ids": [row["id"] for row in rows if row["selectable"]],
                     "revision": revision}
        return scoped_sources.execute(root, month, scope, run_id=run_id, source_job=source_job,
                                      observed_on=observed_on, publish_identities=supported,
                                      publication_lock=publication_lock, publish_sources=publish_sources, diagnose=diagnose,
                                      month_reads=month_reads, review_files=review_files, source_reads=source_reads, stage_candidate=stage_candidate,credential_delivery=credential_delivery, log=log, archive_extract=archive_extract,refund_files=refund_files)
    except CorrectionError as exc:
        raise CloseError(exc.detail) from exc


def _legacy_extract(root, month, *, log, archive_extract, source_job, observed_on, publication_lock, publish_sources, diagnose,
                    month_reads, review_files, source_reads, stage_candidate, credential_delivery, refund_files):
    """Legacy CLI selects the complete month, keeping the old evidence format."""
    from core.contracts import request_memo
    from core.application import extraction_versions as extract_versions
    src = root / "imports" / month
    if not src.exists():
        raise CloseError("账单目录不存在：这个月还没有上传任何账单",
                         debug=f"账单目录不存在: {src}")

    from core.statement_ownership import inspect_month
    bank_statements = inspect_month(root, month)
    if bank_statements.errors:
        raise CloseError(next(iter(bank_statements.errors.values())))

    # Identification before extraction retains the legacy preflight, including
    # refusal before online work if a local file cannot be identified safely.
    cleanup_stale_secret_copies(root,month,credential_delivery=credential_delivery, log=log)
    copied = activate_api_sources(root,month,credential_delivery=credential_delivery, log=log)
    try:
        files, apis = bill_inputs(root, month)
        statements = {n for n in files if wise_statement_period(n)}
        if statements:
            apis = [name for name in apis if name != API_FILES["wise"]]
        shots = [n for n in files if n not in statements and channels_mod.is_enrichment(channels_mod.owner_of(n)[0])]
        files = [n for n in files if n not in shots]
        auxiliary = (f'，{len(shots)} 份辅助资料' if any(Path(n).suffix.lower() == '.csv' for n in shots)
                     else f'、{len(shots)} 张辅助截图') if shots else ''
        log.say(f"识别 {len(files)} 份账单" + auxiliary
            + (f"，并向 {len(apis)} 个在线渠道取数" if apis else "") + "…")
        with tempfile.TemporaryDirectory(prefix=f"ledger-extract-{month}-") as temp:
            work = Path(temp)
            output = work / f"extracted-{month}.bean"
            output.touch()
            previous = root / "ledger" / output.name
            previous_digest = source_reads.aggregate_digest(root, month)
            prior = prior_extract_state(root, month, previous, debug=log.debug, month_reads=month_reads, policy_files=refund_files.policy_files, source_reads=source_reads)
            snapshot = input_snapshot(root, month, source_reads=source_reads)
            queue_file = queue_path(root, month)
            queue_before = queue_file.read_bytes() if queue_file.is_file() else None
            request = {"month": month, "source": str(src)}
            identified = source_job("identify", request)
            if identified.code:
                raise CloseError(code=identified.code)
            extracted = source_job("extract", {**request, "output": str(output)})
            if extracted.code:
                try:
                    _record_native_conflicts(root, month, extracted.reports.native, snapshot, publish_sources=publish_sources)
                except (OSError, ValueError) as exc:
                    log.debug(f"识别冲突详情未能保存：{exc}")
                raise CloseError(code=extracted.code)
            version_report = extracted.reports.versions
            if version_report is None:
                raise CloseError("识别来源版本报告不完整，请重新识别。")
            capabilities = extract_versions.manifest(version_report["sources"], snapshot, version_report["versions"])
            window = window_notices(extracted.reports.window)
            ali = extracted.reports.alipayhk
            enrich_report = meaningful_enrichment(extracted.reports.enrichment)
            wise = extracted.reports.wise
            if wise is not None and (not isinstance(wise, dict) or wise.get("version") != 1
                                     or not isinstance(wise.get("activities"), list)):
                raise CloseError("Wise 原币来源报告无效，请重新识别")
            for row in window:
                log.say(f"·· 月窗口：{row['name']}——{row['notice']}")
            readable = {name for _line, name in month_reads.extracted_sections(output, legacy_posting_names=True)}
            ok = len(set(files) & readable)
            log.say(f"识别完成：{ok} 份可读" + (f"，{len(files) - ok} 份读不了" if len(files) > ok else ""))
            if apis:
                log.say(f"·· 在线渠道 {len(set(apis) & readable)}/{len(apis)} 个取到数据")
            with publication_lock(root), request_memo.fresh():
                if source_reads.aggregate_digest(root, month) != previous_digest:
                    raise CloseError("识别期间原识别结果已有变动，请重新识别。")
                if (queue_file.read_bytes() if queue_file.is_file() else None) != queue_before:
                    raise CloseError("识别期间确认清单已有变动，请重新识别。")
                if (input_snapshot(root, month, source_reads=source_reads) != snapshot
                        or inspect_month(root, month) != bank_statements):
                    raise CloseError("识别期间账单或核对依据已有变动，请重新识别。")
                transactions, items, unresolved = scoped_sources.publish_legacy(
                    root, month, work, output, inputs=snapshot, capabilities=capabilities,
                    prior=prior, ali=ali, enrich=enrich_report, window=window, wise=wise, observed_on=observed_on,
                    publication_lock=publication_lock, publish_sources=publish_sources, diagnose=diagnose,
                    month_reads=month_reads, review_files=review_files, source_reads=source_reads, stage_candidate=stage_candidate,
                 log=log, archive_extract=archive_extract,refund_files=refund_files)
            log.say(f"读出 {transactions} 笔交易")
            log.say(f"确认清单 {items} 笔，待确认 {unresolved} 笔")
            reconcile_line(root, month, say=log.say)
            log.debug(f"审核队列 → {queue_file}：{items} 项，未决 {unresolved} 项")
            return unresolved
    finally:
        deactivate_api_sources(copied)


def _record_native_conflicts(root, month, report, snapshot, *, publish_sources):
    """A failed full extraction may publish diagnostics without replacing facts."""
    if report and report.get("version") == 1 and report.get("identity_conflicts"):
        content = (json.dumps({**report, "source_snapshot": snapshot}, ensure_ascii=False,
                              sort_keys=True, indent=2) + "\n").encode("utf-8")
        publish_sources(root, {f"runs/native-conflicts-{month}.json": content})
