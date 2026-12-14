"""Subprocess entry points for source parsing and deterministic aggregation."""
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import sys
from pathlib import Path
from types import SimpleNamespace
import base64
import json
import re

from core.source_rules import coverage as _coverage
from core.journal.core import data
from core.journal.parser import parser, printer
from importers.ingestion import extract, identify

from core.application.channel_catalogue import by_id, statement_identity
from core.contracts.statement_csv import REASSIGN, StatementError
from core.contracts.source_bindings import NATIVE_FIELDS, transaction_revision
from core.contracts.source_formats import API_FILES, wise_statement_period
from core.online_fetch import SourceError
from importers import alipayhk_reconcile, enrich, month_window, native_events, wechathk_shots, shot_receipts
from importers.source_reports import collector
from importers.wallet_evidence import WalletEvidence


def _declared_file(path, cid):
    if cid == "wise":
        return wise_statement_period(path.name)
    if cid not in ("wechat", "alipay_cn"):
        return None
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            text = "\n".join(str(cell) for row in workbook.active.iter_rows(max_row=22, values_only=True)
                             for cell in row if cell is not None)
        finally:
            workbook.close()
    elif path.suffix.lower() == ".csv":
        with path.open("rb") as stream:
            content = stream.read(16384)
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeError:
                continue
        else:
            return None
    else:
        return None
    values = [re.search(label + r"[：:]\s*[\[【]?([0-9]{4}-[0-9]{2}-[0-9]{2})(?:[ T]([0-9]{2}:[0-9]{2}:[0-9]{2}))?", text)
              for label in ("起始时间", "终止时间")]
    if all(values):
        left, right = (date.fromisoformat(value.group(1)) for value in values)
        if values[0].group(2) not in (None, "00:00:00"):
            left += timedelta(days=1)
        if values[1].group(2) not in (None, "23:59:59"):
            right -= timedelta(days=1)
        if left <= right:
            return left, right
    return None


def _source_failure(exc):
    from core.contracts.source_errors import SourceAccountError
    from importers.n26_pdf import InspectionError
    if isinstance(exc, SourceAccountError):
        return dict(code=exc.reason_code, detail=str(exc),
                    recovery_action="check_credentials" if exc.reason_code.startswith("ibkr_") else "retry")
    if isinstance(exc, StatementError):
        return dict(code='statement_owner', detail=str(exc), recovery_action='retry')
    if isinstance(exc, InspectionError):
        return dict(code=exc.reason_code, detail=str(exc), recovery_action="retry")
    if isinstance(exc, SourceError):
        from core.wise_funding_csv import MISSING_TRUNCATED_CSV
        if exc.channel == "Wise" and exc.phase == MISSING_TRUNCATED_CSV:
            return dict(code="wise_funding_csv_required", recovery_action="upload_wise_csv",
                        detail="Wise的付款记录未列出全部出资币种，请上传本期Wise交易历史CSV后重试；其他来源可继续识别。")
        if exc.channel == "Wise" and exc.phase == "分币种账单实际出资" and exc.status == 403:
            return dict(code="wise_statement_access", recovery_action="upload_wise_csv",
                        detail="Wise暂不能提供这笔付款的实际扣款明细，请上传本期Wise交易历史CSV后重试；其他来源可继续识别。")
        if exc.status == 401 or exc.reason == "authorization":
            return dict(code=exc.reason, detail="请检查该来源的连接设置，然后重试。",
                        recovery_action="check_credentials")
        if exc.reason in ("incomplete", "protocol"):
            return dict(code=exc.reason, detail="请核对该来源的资料后重新识别。", recovery_action="retry")
        return dict(code=exc.reason, detail="暂时无法取得资料，请稍后重试。", recovery_action="retry")
    return dict(code=getattr(exc, "reason_code", "source_parse_failed"),
                detail="该来源未能完整识别，请核对原件或取数设置后重试。", recovery_action="retry")


def parse_part(spec, run):
    registry = run.registry
    registered = {id(imp): (cid, version) for cid, imp, version in registry}
    groups, dates, intervals, existing = [], [], [], []
    if spec["channel_id"] == "n26" and len(spec["paths"]) != 1:
        from importers.n26_pdf import InspectionError
        raise InspectionError("n26_statement_count", "请为 N26 提供一份完整月结 PDF。")
    channel = by_id(spec['channel_id']) or {}
    community = channel.get('community_csv') or spec['channel_id'].startswith('csv_')
    bank = channel.get('account_statement')
    if community and (not spec.get('account_id') or len(spec['paths']) != 1):
        raise StatementError(REASSIGN)
    if bank and spec.get('account_id') and len(spec['paths']) > 1:
        raise StatementError(REASSIGN)
    for filename in spec["paths"]:
        path = Path(filename)
        if community:
            if statement_identity(path.name) != (spec['channel_id'], spec['account_id'], spec['month']):
                raise StatementError(REASSIGN)
        elif bank:
            from core.statement_ownership import statement_account
            statement_account(getattr(run, 'config', None), spec['channel_id'], filename, account_id=spec.get('account_id'))
        importer = identify.identify([imp for _, imp, _ in registry], filename)
        if importer is None:
            raise ValueError("document not recognized")
        cid, version = registered[id(importer)]
        if cid != spec["channel_id"] and (community or cid != "demo_csv" or spec["channel_id"] == "n26"):
            raise ValueError("document matched another source")
        entries = extract.extract_from_file(importer, filename, existing)
        if community:
            version = getattr(importer, 'statement_version', None) or version
        existing.extend(entries)
        dates.extend(entry.date for entry in entries if isinstance(entry, data.Transaction))
        explicit = _declared_file(path, spec["channel_id"])
        if explicit:
            intervals.append(explicit)
        group = dict(name=path.name, channel=cid, version=version, account=importer.account(filename),
                     entries=[printer.format_entry(entry) for entry in entries],
                     lines=[(entry.meta or {}).get("lineno") for entry in entries],
                     evidence=[asdict(item) for item in importer.wallet_evidence_for(filename)]
                              if hasattr(importer, "wallet_evidence_for") else [])
        if cid == "n26" or community:
            group["statement_summary"] = importer.statement_summary
        if cid == "alipayhk" and hasattr(importer, "coverage_for"):
            coverage = importer.coverage_for(filename)
            intervals.extend(coverage)
            group["wallet_coverage"] = [[left.isoformat(), right.isoformat()]
                                        for left, right in coverage]
        if spec.get("collect_identities"):
            group["native_proofs"] = [
                dict(zip(NATIVE_FIELDS, proof.key)) if proof is not None else None
                for entry in entries
                for proof in (native_events.identity(entry) if isinstance(entry, data.Transaction) else None,)
            ]
        if cid == "wechathk_shots":
            image = path.read_bytes()
            shot = importer.parse_snapshot(filename, image)
            if not shot["items"] or shot.get("unreadable"):
                raise ValueError("screenshot rows incomplete")
            group["shot"] = shot_receipts.encode(shot)
            group["image"] = base64.b64encode(image).decode("ascii")
            group["image_sha256"] = sha256(image).hexdigest()
            if basis := shot_receipts.engine():
                group["shot_engine"] = basis
                group["shot_seal"] = shot_receipts.seal(path.name, group["image_sha256"], basis, group["shot"])
        groups.append(group)
        intervals.extend(getattr(importer, "source_coverage", ()) or ())
    if (spec["kind"] == "online" and spec["channel_id"] in ("wise", "kraken") and groups
            and any(Path(name).name == API_FILES[spec["channel_id"]] for name in spec["paths"])):
        # These importers fetch the requested month with a checked pagination
        # chain. A current day is only a partial observation.
        start, end = month_window.window(spec["month"])
        through = min(end - timedelta(days=1), date.today() - timedelta(days=1))
        if start <= through:
            intervals.append((start, through))
    coverage = _coverage(intervals, dates, community_month=spec["month"] if community else None)
    return dict(groups=groups, coverage=coverage, window=list(run.window.stats.values()))


def _read_group(group, filename):
    directives = []
    for text, line in zip(group["entries"], group["lines"], strict=True):
        entries, errors, _ = parser.parse_string(text, report_filename=filename)
        if errors or len(entries) != 1:
            raise ValueError("unreadable source directive")
        entry = entries[0]
        if line is not None:
            entry = entry._replace(meta={**entry.meta, "lineno": line})
        directives.append(entry)
    return directives


def _wallet(row):
    return WalletEvidence(**{**row, "date": date.fromisoformat(row["date"]), "amount": Decimal(row["amount"])})


def combine(spec, config, root, report_paths, *, history_dependencies, reports=None):
    from core.adapters.json_files import read_json
    parsed, registry, shots = [], [], {}
    month = spec["month"]
    folder = Path(spec["work"]) / month
    originals = (Path(root) / "imports").resolve()
    if folder.resolve().is_relative_to(originals) or Path(spec["output"]).resolve().is_relative_to(originals):
        raise ValueError("Cannot stage extraction over original documents.")
    folder.mkdir(parents=True, exist_ok=True)
    sources = {}
    for group in spec["groups"]:
        name = group["name"]
        if Path(name).name != name or "/" in name or "\\" in name or name in sources:
            raise ValueError("ambiguous cached filename")
        filename = str(folder / name)
        evidence = tuple(_wallet(row) for row in group["evidence"])
        wallet_coverage = tuple((date.fromisoformat(left), date.fromisoformat(right))
                                for left, right in group.get("wallet_coverage", ()))
        importer = SimpleNamespace(enrichment="shot" in group, legacy_final=group.get("legacy_final", False),
                                   wallet_evidence_for=lambda _, items=evidence: items,
                                   coverage_for=lambda _, intervals=wallet_coverage: intervals)
        if importer.enrichment:
            Path(filename).write_bytes(base64.b64decode(group["image"], validate=True))
            shots[filename] = shot_receipts.decode(group["shot"])
        entries = _read_group(group, filename)
        if "identity_records" in group:
            from core.source_membership import attach, members
            from core.contracts.identity import reject_reserved
            reject_reserved(entries)
            if any(members(entry) for entry in entries):
                raise ValueError("raw source cannot define its own membership")
            for i, record in enumerate(group["identity_records"]):
                if record is not None:
                    entries[i] = attach(entries[i], (record,))
        item = (filename, entries, group["account"], importer)
        parsed.append(item)
        registry.append((group["channel"], importer, group["version"]))
        sources[name] = group["channel"]
    extract.sort_extracted_entries(parsed)
    parsed = native_events.make_hook(registry, root, month=month,
                                    report_path=report_paths.get(native_events.REPORT_ENV),
                                    collect=collector(reports, "native"))(parsed, [])
    preserved = [item for item in parsed if item[3].legacy_final]
    parsed = [item for item in parsed if not item[3].legacy_final]
    try:
        parsed = alipayhk_reconcile.make_hook(
            config, registry, history_dependencies=history_dependencies,
            allow_missing_funding=True, root=root, month=month,
            report_path=report_paths.get(alipayhk_reconcile.REPORT_ENV),
            collect=collector(reports, "alipayhk"),
        )(parsed, [])
    except ValueError:
        report_path = report_paths.get(alipayhk_reconcile.REPORT_ENV)
        report = reports.alipayhk if reports is not None else (
            read_json(report_path, {}) if report_path else {})
        if not report or report.get("code") != "bank_source_missing":
            raise
        # Legacy HK wallets are evidence until the funding statement arrives.
        # Do not publish their pre-reconciliation synthetic cash legs.
        cids = {id(imp): cid for cid, imp, _ in registry}
        parsed = [(fn, [] if cids[id(imp)] == "alipayhk" else entries, account, imp)
                  for fn, entries, account, imp in parsed]
    history = shot_receipts.PreviousMonth(root, month, spec.get("prior_shot_evidence"),
                                          expected_dependencies=spec.get("prior_shot_dependencies"))
    enrich.make_hook(
        config, registry, root=root, month=month, report_path=report_paths.get(enrich.REPORT_ENV),
        collect=collector(reports, "enrichment"),
        shot_parser=lambda p: shots[str(p)] if str(p) in shots else history.parse(p),
    )(parsed, [])
    output = [(str(Path(root) / "imports" / month / Path(fn).name), entries, account, imp)
              for fn, entries, account, imp in parsed + preserved]
    extract.sort_extracted_entries(output)
    result = dict(sources=sources)
    if receipt := history.receipt():
        result["prior_shot_evidence"] = receipt
    if spec.get("collect_identities"):
        from core.source_membership import members
        result["aggregate"] = [
            dict(content_revision=transaction_revision(entry), members=list(members(entry)))
            for _name, entries, _account, _importer in output for entry in entries
            if isinstance(entry, data.Transaction) and not entry.meta.get(extract.DUPLICATE)
        ]
        if any(not row["members"] for row in result["aggregate"]):
            raise ValueError("aggregate transaction lacks trusted source members")
    extract.write_extracted_entries(output, spec["output"], newline="\n")
    return result


def execute_request(command, spec, root, report_paths, *, make_import_run, load_config,
                    history_dependencies, reports=None):
    try:
        month = spec["month"]
        root = Path(root).resolve()
        if command == "source-part":
            statements = spec.get("wise_statement_paths")
            run = make_import_run(root, month, report_paths=report_paths, reports=reports,
                                  selected_channel=spec["channel_id"],
                                  **({"wise_statement_paths": statements} if statements else {}))
            result = parse_part(spec, run)
        else:
            result = combine(spec, load_config(root, month), root, report_paths,
                             history_dependencies=history_dependencies, reports=reports)
    except Exception as exc:
        if command == "source-part":
            failure = _source_failure(exc)
        else:
            failure = {"code": getattr(exc, "code", "source_aggregation_blocked"),
                       "detail": "本期来源不能安全合并，原有识别结果及人工确认已保留。", "recovery_action": "retry"}
        print(f"[debug] {command}: {type(exc).__name__}", file=sys.stderr)
        return 1, {"error": failure}
    return 0, result
