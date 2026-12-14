"""Gather approved source instances, then prepare and publish one monthly result."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile

import yaml
from core.journal.parser import parser, printer

from core import source_admission, source_rules
from core.application import extraction_versions as extract_versions
from core.contracts import source_evidence
from core.source_input_snapshot import COMMUNITY_PREFIX, dependency_snapshot
from core.adapters.source_attempt_records import read_attempts
from core import wise_original_currency
from core.application import month_review
from core.application.ports.source_candidate import StageSourceCandidate
from core.application.month_inputs import extracted_balances, merged_extracted, write_extract_trailer
from core.contracts.errors import CloseError, CorrectionError
from core.contracts.source_formats import WINDOWED, wallet_filename, with_sources
from core.source_input_snapshot import uploaded_source_snapshot
from core.contracts.source_job import SourceReports


def _bytes(doc):
    return (json.dumps(doc, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def _error(code, detail, action="retry"):
    return dict(code=code, detail=detail, recovery_action=action)


def _source_versions(groups, versions):
    ids = {group["channel"] for group in groups}
    used = set(ids)
    if ids.intersection(WINDOWED | {"ibkr"}):
        used.add("month_window")
    if any(wallet_filename(group["name"]) for group in groups):
        used.add("wallet_instances")
    for source, dependency in (("wise", "wise_funding"), ("wise", "wise_funding_csv"),
                               ("ibkr", "dividend_tax"), ("za_invest", "investment_sources")):
        if source in ids:
            used.add(dependency)
    return {key: versions[key] for key in sorted(used) if key in versions}


def _descriptor(row):
    descriptor = {key: row[key] for key in ("id", "channel_id", "account_id", "kind", "label")}
    if row.get("community_csv"):
        descriptor.update(community_csv=True, format_id=row["format_id"])
    return descriptor


def _part(root, month, row, versions, *, source_job, credential_delivery, collect_identities=False):
    folder = root / "imports" / month
    is_wise = row["kind"] == "online" and row["channel_id"] == "wise"
    statements = [str(folder.resolve() / name) for name in row["files"]] if is_wise else []

    def run(paths):
        return source_job("source-part",
                          dict(paths=paths, month=month, kind=row["kind"],
                               channel_id=row["channel_id"], account_id=row.get('account_id'),
                               collect_identities=collect_identities,
                               **({"wise_statement_paths": statements} if statements else {})))

    if statements:
        # All files belong to Wise's single logical source. One statement is
        # the worker entry point, and the whole selected set is its input.
        child = run(statements[:1])
    elif row["kind"] == "online":
        from core.contracts.credential_values import CredentialError

        try:
            with credential_delivery.provision_source_job(root, month, row["channel_id"]) as path:
                if path is None:
                    return None, _error("authorization", "请先检查在线取数设置。", "check_credentials")
                child = run([str(path)])
        except CredentialError:
            return None, _error("authorization", "请先检查在线取数设置。", "check_credentials")
    else:
        child = run([str(folder / name) for name in row["files"]])
    result = child.value
    if result.get("error"):
        return None, result["error"]
    groups = result["groups"]
    if row.get("community_csv"):
        # An empty part normally requests removal. A bound statement instead
        # needs one verified group, even when it contains zero transactions.
        from core.community_statements import retained_versions
        versions = retained_versions(root, month, versions, account_id=row['account_id'])
        group = groups[0] if len(groups) == 1 else {}
        summary = group.get("statement_summary") or {}
        channel = row["channel_id"]
        if (not summary or [group.get("name")] != row["files"] or group.get("channel") != channel
                or not versions.get(channel) or group.get("version") != versions[channel]
                or not row["_inputs"].get(COMMUNITY_PREFIX + row["id"])
                or summary.get("format_id") != row["format_id"]
                or summary.get("file_sha256") != row["_inputs"].get(group["name"])
                or summary != row.get("_statement_summary")):
            return None, _error("source_input_changed", "CSV 原件、账户绑定或读取规则已变动，请重新识别。")
        group["statement_summary"] = source_rules.statement_summary(summary)
        result["coverage"] = source_rules.statement_coverage(group["statement_summary"])
    if row["channel_id"] == "wechathk_shots":
        for group in groups:
            digest = group.pop("image_sha256", None)
            if not digest or digest != row["_inputs"].get(group["name"]):
                return None, _error("source_input_changed", "微信香港截图已变动，请重新识别。")
    bundle = dict(descriptor=_descriptor(row), groups=groups,
                  coverage=result["coverage"], window=result["window"],
                  inputs=row["_inputs"], config=source_evidence.parser_config(row["_config"]),
                  versions=_source_versions(groups, versions))
    if row["channel_id"] == "wise" and child.reports.wise is not None:
        evidence = child.reports.wise
        if evidence.get("version") != 1 or not isinstance(evidence.get("activities"), list):
            return None, _error("wise_evidence_invalid", "Wise资金来源报告不完整，请重试。")
        bundle["wise_evidence"] = evidence
    return bundle, None


def _legacy(root, month, rows, selected, *, month_reads):
    """Retain proven independent online sections; re-read coupled originals."""
    path = root / "ledger" / f"extracted-{month}.bean"
    if not path.is_file():
        if month_reads.block_filled(root, month):
            raise source_evidence.error("原入账来源缺少识别依据，不能以局部结果覆盖。")
        return {}, []
    old, errors, _ = parser.parse_file(str(path))
    sections = month_reads.extracted_sections(path)
    if errors or (old and not sections) or len({name for _, name in sections}) != len(sections):
        raise source_evidence.error("旧识别分节无法可靠拆分，请恢复原件后核对。")
    version_record = extract_versions.read_manifest(path) or {}
    if version_record.get("invalid"):
        raise source_evidence.error("旧识别版本依据损坏，不能局部覆盖。")
    old_versions = version_record.get("versions") or extract_versions._legacy_versions(root, month, path.read_bytes())
    from core.community_statements import retained_versions
    current_versions = retained_versions(root, month, extract_versions.current_versions(),
                                         names={name for _, name in sections})
    old_inputs = (month_reads.extract_trailer(path) or {}).get("inputs", {})
    by_name = {name: row for row in rows if row["channel_id"] != "unknown" for name in row["files"]}
    by_online = {row["channel_id"]: row for row in rows if row["kind"] == "online"}
    online = {name: cid for cid, name in source_evidence.API_FILES.items()}
    entries = {name: [] for _, name in sections}
    for name, entry in with_sources(old, sections):
        if name not in entries:
            raise source_evidence.error("旧账单条目缺少来源分节，不能局部覆盖。")
        entries[name].append(entry)
    retained, rebuild = {}, {}
    for name, values in entries.items():
        if name in online:
            cid = online[name]
            row = by_online.get(cid)
            identity = row["id"] if row else source_evidence._id(cid, None, "online")
            if cid not in (old_versions or {}) or version_record.get("sources", {}).get(name, cid) != cid:
                raise source_evidence.error(f"旧 {cid} 来源的识别版本无法核实，原结果已保留。")
            if any((value.meta or {}).keys() & {"native_event_id", "native_duplicate_sources",
                       "wallet_match", "alipayhk_source", "merged_sources"} for value in values):
                raise source_evidence.error(f"旧 {cid} 结果含跨源处理，不能独立保留。")
            descriptor = (_descriptor(row) if row else dict(id=identity, channel_id=cid, kind="online",
                          account_id=None, label=cid))
            group = dict(name=name, channel=cid, version=old_versions[cid], account="",
                         entries=[printer.format_entry(value) for value in values],
                         lines=[value.meta.get("lineno") for value in values], evidence=[], legacy_final=True)
            retained[identity] = dict(descriptor=descriptor, groups=[group], window=[],
                                      inputs={}, config=None, versions=_source_versions([group], old_versions),
                                      coverage={"from": None, "to": None, "kind": "unknown"})
            continue
        row = by_name.get(name)
        if row is None:
            # A source explicitly selected for removal has no current file.
            row = next((r for r in rows if name in r.get("_legacy_files", [])), None)
        if row is None:
            raise source_evidence.error(f"请先恢复旧来源的本地原件「{name}」，旧识别结果已保留。")
        if row["id"] in selected:
            rebuild[row["id"]] = row  # needed if the selected parser fails
            continue
        consumed = row["_inputs"] if row.get("community_csv") else row["files"]
        if not row["files"] or any(old_inputs.get(file) != row["_inputs"].get(file) for file in consumed):
            raise source_evidence.error(f"旧来源「{row['label']}」的原件无法核实，请明确选择重新识别。")
        previous_channel = version_record.get("sources", {}).get(name, row["channel_id"])
        if row.get("community_csv") and (previous_channel != row["channel_id"]
                or not current_versions.get(previous_channel) or row["_legacy_changed"]):
            raise source_evidence.error("旧 CSV 的原件、绑定或读取规则已变化，请明确选择重新识别。")
        if not old_versions or old_versions.get(previous_channel) != current_versions.get(previous_channel):
            raise source_evidence.error(f"旧来源「{row['label']}」的解析版本已有变化，请明确选择重新识别。")
        rebuild[row["id"]] = row
    return retained, list(rebuild.values())


def _check_statement_bundles(bundles):
    """An old channel-only result and its rebound source must never both publish."""
    from core.application.channel_catalogue import by_id
    seen = set()
    for bundle in bundles.values():
        cid = bundle['descriptor']['channel_id']
        if not bundle['descriptor'].get('community_csv') and not (by_id(cid) or {}).get('account_statement'):
            continue
        for group in bundle['groups']:
            name = group['name']
            digest = bundle['inputs'].get(name)
            if (cid, name) in seen or (digest and (cid, digest) in seen):
                raise source_evidence.error('同一结单还有旧来源的识别结果，请同时选择新旧来源重新识别。')
            seen.add((cid, name))
            if digest:
                seen.add((cid, digest))


def _aggregate_versions(bundles, current):
    from core.community_statements import combined_version
    versions = dict(current)
    statement_versions = {}
    for bundle in bundles.values():
        for key, value in bundle["versions"].items():
            if key.startswith('csv_'):
                statement_versions.setdefault(key, set()).add(value)
            elif key not in current or value != current[key]:
                versions[key] = value
    versions.update({key: combined_version(values) for key, values in statement_versions.items()})
    return versions


def _blockers(ali, enrich):
    blockers = []
    if ali and (ali.get("code") == "bank_source_missing" or
                any(row.get("status") == "funding_pending" for row in ali.get("items", []))):
        blockers.append(source_rules.block("funding_source_pending",
                        "有钱包支付待出资银行原始流水核对，暂不记为现金。", ["close"]))
    if enrich and (enrich.get("blocking") or any(
            issue.get("status") == "missing_evidence"
            and issue.get("requires_statement", False)
            for issue in enrich.get("issues", []))):
        blockers.append(source_rules.block("funding_evidence_pending",
                        "还有跨币种钱包支付未找到实际扣款，请核对出资银行。", ["close"]))
    return blockers


def _prepare_review(root, month, target, prior, ali, enrich, window, *, log, observed_on, publication_lock, diagnose, month_reads, review_files, refund_files, source_reads, folds=None,
                    identity_review=None):
    if folds is None:
        folds = merged_extracted(root, month, target, want_folds=True,say=log.say,policy_files=refund_files.policy_files, source_reads=source_reads)
    items = month_review.generate_queue(root, month, folds["txns"], extracted_balances(target),
                                        month_reads.extracted_sections(target, legacy_posting_names=True), prior=prior, identity_review=identity_review,
                                        observed_on=observed_on, lock=publication_lock, review_files=review_files)
    month_review.write_alipayhk_report(root, month, ali, review_files=review_files, say=log.say)
    month_review.write_enrich_report(root, month, enrich, review_files=review_files, say=log.say, debug=log.debug)
    month_review.write_matching_report(root, month, folds, window=window, diagnose=diagnose, review_files=review_files, say=log.say, debug=log.debug)
    from core.contracts import request_memo
    with request_memo.fresh(), request_memo.scope():
        unresolved = month_review.unresolved_count(root,month,refund_files=refund_files)
    return len(folds["txns"]), len(items), unresolved


def publish_legacy(root, month, work, output, *, log, archive_extract, inputs, capabilities,
                   prior, ali, enrich, window, wise, observed_on, publication_lock, publish_sources, diagnose,
                   month_reads, review_files, source_reads, stage_candidate: StageSourceCandidate, refund_files):
    """Stage the full-month compatibility output in the same source journal."""
    files = stage_candidate(root, month, work, output, require_ledger=False)
    candidate, target = files.root, files.extracted
    with source_reads.identity_scope(candidate, root):
        if wise is not None:
            value = wise_original_currency.prepare(
                candidate, month, wise["activities"], wise.get("coverage") or [],
                current_txns=merged_extracted(candidate,month,target,say=log.say,policy_files=refund_files.policy_files, source_reads=source_reads),
                refund_files=refund_files,
            )
            files.save_wise_evidence(value)
            inputs = {**inputs, **wise_original_currency.input_dependencies(candidate, month)}
        write_extract_trailer(target, inputs, capabilities, read_sections=month_reads.extracted_sections, say=log.say, debug=log.debug)
        # Preserve the audit copy even when deriving the review queue later fails.
        archive_extract(root, month, target, window=window, enrich=enrich)
        counts = _prepare_review(candidate, month, target, prior, ali, enrich, window,
                                 observed_on=observed_on, publication_lock=publication_lock, diagnose=diagnose, month_reads=month_reads, review_files=review_files, log=log,refund_files=refund_files,source_reads=source_reads)
    artifacts = files.publication_bytes(scoped=False)
    artifacts[f"runs/native-conflicts-{month}.json"] = None
    publish_sources(root, artifacts)
    return counts


def _candidate(root, month, effective, successful, work, output, combined, versions, index, ali, enrich,
               *, log, observed_on, publication_lock, diagnose, month_reads, review_files, source_reads, stage_candidate,
               identities=None, previous=None, refund_files):
    files = stage_candidate(root, month, work, output)
    candidate, target = files.root, files.extracted
    prior = month_review.prior_extract_state(root, month, root / "ledger" / f"extracted-{month}.bean", debug=log.debug,month_reads=month_reads,policy_files=refund_files.policy_files, source_reads=source_reads)
    with source_reads.identity_scope(candidate, root):
        # Prepare retained provider evidence only when its result is used;
        # a failed/unselected fetch never replaces the previous pool.
        wise = next((b["wise_evidence"] for b in successful.values() if b.get("wise_evidence")), None)
        if wise is not None:
            value = wise_original_currency.prepare(candidate, month, wise["activities"],
                    wise.get("coverage") or [], current_txns=merged_extracted(candidate,
                        month, target, bind_published=False,say=log.say,
                        policy_files=refund_files.policy_files,source_reads=source_reads),refund_files=refund_files)
            files.save_wise_evidence(value)
            index["dependencies"].pop(wise_original_currency.RELATIVE_PATH, None)
            index["dependencies"].update(wise_original_currency.input_dependencies(candidate, month))
        inputs = {name: value for bundle in effective.values() for name, value in bundle["inputs"].items()
                  if not name.startswith("@") or name.startswith(COMMUNITY_PREFIX)}
        wise_csv = {key: value for bundle in effective.values()
                    if bundle["descriptor"]["channel_id"] == "wise"
                    for key, value in bundle["inputs"].items() if key.startswith("@imports/")}
        if wise_csv:
            inputs[f"@wise_funding/csv/{month}"] = source_evidence.digest(wise_csv)
        inputs.update(index["dependencies"])
        capability = extract_versions.manifest(combined["sources"], inputs, _aggregate_versions(effective, versions))
        write_extract_trailer(target, inputs, capability, read_sections=month_reads.extracted_sections, say=log.say, debug=log.debug)
        window = [w for bundle in effective.values() for w in bundle["window"] if w.get("notice")]
        folds, review = None, None
        if identities is not None:
            from core.source_identity_publish import prepare_identities
            previous_extract = root / "ledger" / target.name
            same_legacy = (previous is None
                           and previous_extract.is_file()
                           and previous_extract.read_bytes() == target.read_bytes())
            legacy_snapshot = None
            if previous and previous["version"] == 1:
                from core.source_identity_legacy import snapshot
                legacy_snapshot = snapshot(root, month, previous, work / "prior-extract.bean",
                                           source_reads=source_reads)
            folds, review = prepare_identities(candidate, month, target, index, combined,
                                               identities, previous, inputs, unmodified_legacy=same_legacy,
                                               legacy_snapshot=legacy_snapshot,
                                               policy_files=refund_files.policy_files, source_reads=source_reads)
        files.save_index(index)
        _, _, count = _prepare_review(candidate, month, target, prior, ali, enrich, window,
                                      observed_on=observed_on, publication_lock=publication_lock,
                                      folds=folds, identity_review=review, diagnose=diagnose, month_reads=month_reads, review_files=review_files, log=log,refund_files=refund_files,source_reads=source_reads)
    return files.publication_bytes(scoped=True), count


def execute(root, month, scope, *, log, archive_extract, run_id, observed_on, source_job, publication_lock, publish_sources, diagnose,
            month_reads, review_files, source_reads, stage_candidate: StageSourceCandidate, credential_delivery, publish_identities=False, refund_files):
    root = Path(root)
    attempts_path = source_evidence.attempt_path(root, month)
    original_attempts = read_attempts(root, month).get("sources", {})
    try:
        scope, rows, index = source_admission.validate_scope(root, month, scope, identify_workspace=source_reads.workspace_key, reads=source_reads)
    except CorrectionError:
        if run_id:
            result = source_evidence.result_path(root, run_id).relative_to(root).as_posix()
            publish_sources(root, {result: _bytes(dict(extract_outcome="blocked", source_results=[]))})
        raise
    publish_identities = publish_identities or bool(index and index["version"] == 2)
    versions = extract_versions.current_versions()
    selected = set(scope["source_ids"])
    effective = deepcopy(index["sources"]) if index else {}
    if publish_identities and index and index["version"] == 1:

        for bundle in effective.values():
            for group in bundle["groups"]:
                group.pop("native_proofs", None)
                group.pop("identity_records", None)
    attempts = deepcopy(original_attempts)
    results = []

    def finish(outcome, blockers=(), artifacts=None):
        summary = dict(extract_outcome=outcome, source_results=results)
        changes = dict(artifacts or {})
        changes[attempts_path.relative_to(root).as_posix()] = _bytes(dict(sources=attempts, blockers=list(blockers)))
        if run_id:
            changes[source_evidence.result_path(root, run_id).relative_to(root).as_posix()] = _bytes(summary)
        publish_sources(root, changes)
        return outcome

    with tempfile.TemporaryDirectory(prefix="ledger-scoped-") as tmp:
        work = Path(tmp)
        successful = {}
        for row in rows:
            identity = row["id"]
            retained = identity in effective or bool(row["_legacy_files"])
            if identity not in selected:
                results.append(dict(source_id=identity, label=row["label"], outcome="not_selected",
                                    retained_previous=retained, published=False,
                                    code=None, detail=None, recovery_action=None))
                continue
            bundle, failure = _part(root, month, row, versions, source_job=source_job, credential_delivery=credential_delivery,
                                    collect_identities=publish_identities)
            attempt = dict(outcome="failed" if failure else "success", code=None, detail=None, recovery_action=None)
            attempt.update(failure or {})
            attempts[identity] = attempt
            results.append(dict(source_id=identity, label=row["label"], retained_previous=retained and bool(failure),
                                published=False, **attempt))
            if bundle is not None:
                successful[identity] = bundle
        if not successful:
            finish("failed")
            raise CloseError("本次所选来源均未完成，原识别结果及人工确认已保留。")
        reports = SourceReports()
        native_rel = f"runs/native-conflicts-{month}.json"
        try:
            if index is None:
                effective, rebuild = _legacy(root, month, rows, selected, month_reads=month_reads)
                for row in rebuild:
                    if row["id"] in successful:
                        continue
                    if row["id"] in selected:
                        raise source_evidence.error(f"旧来源「{row['label']}」未能重新取得，不能覆盖旧结果。")
                    bundle, failure = _part(root, month, row, versions, source_job=source_job, credential_delivery=credential_delivery,
                                    collect_identities=publish_identities)
                    if failure:
                        raise source_evidence.error(f"保留旧结果需要「{row['label']}」的可读原件。")
                    effective[row["id"]] = bundle
                    attempts[row["id"]] = dict(outcome="success", code=None, detail=None, recovery_action=None)
            for result in results:
                result["retained_previous"] = result["source_id"] in effective and result["outcome"] != "success"
            for identity, bundle in successful.items():
                if not bundle["groups"]:
                    effective.pop(identity, None)
                else:
                    previous = effective.get(identity)
                    if previous and previous.get("declaration") and previous["inputs"] == bundle["inputs"]:
                        bundle["declaration"] = previous["declaration"]
                    effective[identity] = bundle
            _check_statement_bundles(effective)
            output = work / f"extracted-{month}.bean"
            identities = None
            if publish_identities:
                from core.source_identity_index import assign_source_bundles
                identities = assign_source_bundles(effective, index)
            groups = [group for bundle in effective.values() for group in bundle["groups"]]
            used = {group["channel"] for group in groups}
            from core.wallet_funding import source_dependencies
            uses_hk, uses_wallets = source_dependencies(used | {b["descriptor"]["channel_id"] for b in effective.values()})
            new_index = dict(version=1, month=month, sources=effective,
                             coverage_history=(index or {}).get("coverage_history", []),
                             uses_alipayhk=uses_hk, uses_enrichment=uses_wallets)
            # The global hooks read previous-month evidence and saved decisions
            # from the original root. Pin those bytes before running the hooks.
            queue_path = month_review.queue_path(root, month)
            queue_before = queue_path.read_bytes() if queue_path.is_file() else None
            new_index["dependencies"] = dependency_snapshot(root, month, new_index, source_reads=source_reads)
            child = source_job("source-combine",
                                       dict(month=month, work=str(work / "aggregate"), output=str(output),
                                            groups=groups, collect_identities=publish_identities,
                                            prior_shot_evidence=(index or {}).get("prior_shot_evidence"),
                                            prior_shot_dependencies=new_index["dependencies"] if new_index["uses_enrichment"] else None))
            merged, reports = child.value, child.reports
            if merged.get("error"):
                raise source_evidence.error(merged["error"]["detail"], code=merged["error"]["code"])
            if merged.get("prior_shot_evidence"):
                new_index["prior_shot_evidence"] = merged["prior_shot_evidence"]
            ali, enrich = reports.alipayhk, reports.enrichment
            new_index["blockers"] = _blockers(ali, enrich)
            with publication_lock(root):
                source_admission.validate_scope(root, month, scope, identify_workspace=source_reads.workspace_key, reads=source_reads)
                if (queue_path.read_bytes() if queue_path.is_file() else None) != queue_before:
                    raise source_evidence.error("识别期间确认清单已有变动，请重新识别。")
                if dependency_snapshot(root, month, new_index, source_reads=source_reads) != new_index["dependencies"]:
                    raise source_evidence.error("识别期间辅助核对依据已有变动，请重新识别。")
                artifacts, count = _candidate(root, month, effective, successful, work, output, merged, versions,
                                               new_index, ali, enrich, observed_on=observed_on,
                                               identities=identities, previous=index, publication_lock=publication_lock,
                                               diagnose=diagnose, month_reads=month_reads,
                                               review_files=review_files, source_reads=source_reads, stage_candidate=stage_candidate, log=log,refund_files=refund_files)
                for result in results:
                    result["published"] = result["outcome"] == "success"
                finish("complete" if len(successful) == len(selected) else "partial",
                       artifacts={**artifacts, native_rel: None})
        except (CorrectionError, CloseError, ValueError, OSError) as exc:
            if not (root / source_evidence.PUBLICATION).exists():
                detail = exc.detail if isinstance(exc, CorrectionError) else "本期来源不能安全合并，请核对原始资料。"
                previous = {row["id"] for row in rows if row["last_success"] is not None}
                for result in results:
                    result["published"] = False
                    result["retained_previous"] = result["source_id"] in previous
                native = reports.native or {}
                diagnostic = {}
                if native.get("identity_conflicts"):
                    diagnostic[native_rel] = _bytes({**native, "source_snapshot": uploaded_source_snapshot(root, month, source_reads=source_reads)})
                finish("blocked", [source_rules.block("source_aggregation_blocked", detail, ["apply", "close"])],
                       artifacts=diagnostic)
                raise CloseError(detail) from None
            raise CloseError("来源发布中断，原恢复记录已保留。") from None
        archive_extract(root, month, root / "ledger" / f"extracted-{month}.bean")
        log.say(f"已更新 {len(successful)} 个来源，确认清单还有 {count} 笔待核对。")
        return count
