"""Publish one complete issued directory and its protected version index."""
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil

import yaml

from core.adapters import archive_index, interim_records, root_lock
from core.adapters.json_files import atomic_bytes
from core.adapters.material_prior_error_records import PATH as MATERIAL_PRIOR_ERRORS
from core.adapters.legacy_read_identity import root_key as workspace_key
from core.adapters.archive_ledger import input_files
from core.adapters.archive_records import _sha256, _walk, latest_archive, read_verified_edition
from core.adapters.report_inputs import FileNotesInputs, issue_digests as _digests
from core.contracts.admission import current_target_permit
from core.contracts.archive_paths import MANIFEST, STATEMENTS, archive_dir, month_root, statement_bytes
from core.contracts.errors import CorrectionError
from core.contracts.query_scope import IssuedVoucherScope


MANIFEST_VERSION = 1
PART_SUFFIX = '.part'
lock = archive_index.lock_version_updates

notes_inputs = FileNotesInputs()


def _contents(directory):
    files = {rel: {"sha256": _sha256(directory / rel), "size": (directory / rel).stat().st_size}
             for rel in _walk(directory) if rel != MANIFEST}
    prefix = 'inputs/'
    watermark = hashlib.sha256("".join(
        f"{rel[len(prefix):]}\t{files[rel]['sha256']}\n" for rel in sorted(files) if rel.startswith(prefix)
    ).encode("utf-8")).hexdigest()
    return files, watermark


def _manifest_bytes(document):
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=200).encode('utf-8')


def freeze_candidate_notes(root, origin, month, archive, evidence, *, make_notes, notes_path, replay):
    """Finalize notes and their manifest on an edition created only in this preview."""
    current_target_permit(root)
    target = archive_dir(root, month, archive)
    original = archive_dir(origin, month, archive)
    if (not root_lock.is_held(os.path.normcase(str(root))) or original.exists()
            or notes_path.parent != root / 'reports' / month or notes_path.resolve() != notes_path
            or target.resolve() != target or latest_archive(root, month) != archive):
        raise CorrectionError('差错附注只可写入本批尚未发行的候选报表。',
                              code='material_prior_error_candidate_invalid', status=409)
    manifest, original_statements = read_verified_edition(target)
    payload = json.loads(original_statements)
    frozen = target / 'inputs'
    evidence_path = frozen / MATERIAL_PRIOR_ERRORS
    if evidence_path.resolve() != evidence_path:
        raise CorrectionError('候选附注的依据位置无法核实。', code='material_prior_error_candidate_invalid', status=409)
    atomic_bytes(evidence_path, evidence)
    notes = make_notes(frozen, month)
    payload['notes'] = notes
    atomic_bytes(target / STATEMENTS, statement_bytes(payload))
    yaml_bytes = yaml.safe_dump(dict(notes, generated_at=manifest['created_at']), allow_unicode=True,
                                sort_keys=False, width=100).encode('utf-8')
    atomic_bytes(target / 'outputs' / notes_path.name, yaml_bytes)
    atomic_bytes(notes_path, yaml_bytes)
    manifest['files'], manifest['watermark'] = _contents(target)
    atomic_bytes(target / MANIFEST, _manifest_bytes(manifest))
    replay(target)
    archive_index.record_success(root, month, archive)
    return notes


def publish(root, month, today, *, workspace_id, materialize, now):
    if not root_lock.is_held(os.path.normcase(str(root))):
        raise CorrectionError('发行报表缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    mdir = month_root(root, month)
    mdir.mkdir(parents=True, exist_ok=True)
    n = archive_index.allocate(root,month)
    final = mdir / f"v{n}"
    part = mdir / f"v{n}{PART_SUFFIX}"
    if part.exists():
        shutil.rmtree(part)          # 上一次中途失败的残骸

    try:
        # ① 输入快照（保持相对布局：这个目录可以直接当 LEDGER_ROOT 用）
        rels = input_files(root, month)
        for rel in rels:
            dst = part / "inputs" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, dst)

        # ② 产出：Excel 交付件原样搬 + 物化一份 statements JSON
        outdir = part / "outputs"
        outdir.mkdir(parents=True, exist_ok=True)
        reports = root / "reports" / month
        if reports.is_dir():
            for rel in _walk(reports):
                dst = outdir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(reports / rel, dst)


        scope = IssuedVoucherScope(workspace_id, month, f"v{n}")
        (part / STATEMENTS).write_bytes(statement_bytes(materialize(root, month, today, issued_scope=scope)))

        # ③ manifest：逐文件内容哈希 + 知识水位
        files, watermark = _contents(part)
        pol_d, est_d = _digests(root, month)
        previous_month = (date.fromisoformat(month + "-01") - timedelta(days=1)).strftime("%Y-%m")
        doc = {
            "version": MANIFEST_VERSION,
            "issue_kind": "formal",
            "month": month,
            "archive": f"v{n}",
            "voucher_scope": {"version": 1, "root": scope.root_key},
            "created_at": now().isoformat(timespec="seconds"),
            "comparatives": {previous_month: latest_archive(root, previous_month)},
            "watermark": watermark,
            "policy_digest": pol_d,
            "estimates_digest": est_d,
            "files": files,
        }
        (part / MANIFEST).write_bytes(_manifest_bytes(doc))
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise

    # ④ 原子落位：rename 之前这一版对列举者不存在，之后一个字节都不再改
    os.replace(part, final)
    archive_index.record_success(root,month,f'v{n}')
    interim_records.clear(root,month)
    return final


def publish_frozen_presentation(root, month, before, *, facts, comparison, render, digest, now):
    """Clone a verified edition and replace only the presentation evidence."""
    current_target_permit(root)
    with lock(root) as root:
        old = archive_dir(root, month, before)
        if old.resolve() != old or latest_archive(root, month) != before:
            raise CorrectionError('原列报版本已有变化，请重新预览。', 'month', 'reporting_fact_stale', 409)
        manifest, saved = read_verified_edition(old)
        number = archive_index.allocate(root, month)
        name = f'v{number}'
        final = old.with_name(name)
        part = old.with_name(name + PART_SUFFIX)
        if part.exists() or final.exists():
            raise CorrectionError('候选列报版已存在，请重新预览。', 'month', 'candidate_incomplete', 409)
        scope = IssuedVoucherScope(workspace_key(root), month, name)

        try:
            shutil.copytree(old, part)
            frozen = part / 'inputs'
            atomic_bytes(frozen / 'config/reporting.yaml', _manifest_bytes(facts))
            # Issued voucher resolution recognizes complete archive paths.
            # Financial statements use the old physical inputs; the copied
            # presentation facts only change the supplementary report view.
            (part / STATEMENTS).write_bytes(statement_bytes(render(old / 'inputs', manifest, saved, scope)))
            ledger_marker = part / 'outputs/.ledger.digest'
            if ledger_marker.is_file():
                atomic_bytes(ledger_marker, (digest(frozen, month) + '\n').encode('utf-8'))
            # A later publication time must not extend the original report's
            # month availability or change any other frozen payload fields.
            manifest.setdefault('financial_rendered_on', str(manifest['created_at'])[:10])
            manifest.update(archive=name, created_at=now().isoformat(timespec='seconds'),
                            voucher_scope={'version': 1, 'root': scope.root_key},
                            comparatives=comparison, presentation_baseline=before)
            manifest['files'], manifest['watermark'] = _contents(part)
            (part / MANIFEST).write_bytes(_manifest_bytes(manifest))
            os.replace(part, final)
            archive_index.record_success(root, month, name)
        except BaseException:
            shutil.rmtree(part, ignore_errors=True)
            raise
        return final
