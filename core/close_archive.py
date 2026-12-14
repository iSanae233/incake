""


































from datetime import datetime
from functools import partial
from core.composition.publication import guard
from pathlib import Path

from config.policy import currencies_of, eq_tech_of
from core.notes import NOTES_VERSION
from core.adapters import accounting_engine_state, archive_edition_files, review_queue_file
from core.adapters.report_source_files import FileReportSources
from core.adapters.archive_edition_files import MANIFEST_VERSION, PART_SUFFIX
from core.adapters.issuance_records import formal_archive
from core.adapters.archive_ledger import input_files, inputs_for_months, load_entries as _load_entries
from core.adapters.archive_records import _sha256, _walk, latest_archive, list_archives, load_manifest, read_archive, read_verified_edition, verify
from core.application import archive_issuance
from core.contracts.archive_paths import (
    ARCHIVES, MANIFEST, STATEMENTS, ArchiveError, _NAME_RE, archive_dir, archives_root, inputs_root,
    is_archive_name, month_root, statement_bytes as _statement_bytes,
)
from core.contracts.operation_paths import month_file
from core.contracts.month_files import reconciliation_path


CODE_ROOT = Path(__file__).resolve().parents[1]
load_entries = _load_entries


def _statements(root, month, today, *, issued_scope=None, issued_currencies=None,
                counterparty_presentation=None, cashflow_presentation=None, notes_version=NOTES_VERSION):
    return archive_issuance.statements(
        root,month,today,entries=_load_entries(root),version=accounting_engine_state.of_root(root),
        allow_empty=month_file(root,month).is_file() or reconciliation_path(Path(root),month).is_file(),
        ccys=currencies_of(root),technical_equity=eq_tech_of(root),
        issued_scope=issued_scope,issued_currencies=issued_currencies,
        counterparty_presentation=counterparty_presentation, cashflow_presentation=cashflow_presentation,
        note_files=archive_edition_files.notes_inputs,entry_files=FileReportSources.entry_files,
        notes_version=notes_version,
    )


def _dump_json(path, payload):
    path.write_bytes(_statement_bytes(payload))


def snapshot(root, month, today=None, *, counterparty_presentation=None, cashflow_presentation=None):
    from core.periods import calendar_period
    from core.application import month_qualification
    from core.composition.ledger_queries import queries

    def require_write(selected):
        guard.require(selected, write=True)
        month_qualification.require_account_review(selected, month, queries=queries, publication=True)

    materialize = _statements
    if counterparty_presentation is not None or cashflow_presentation is not None:
        materialize = partial(_statements, counterparty_presentation=counterparty_presentation,
                              cashflow_presentation=cashflow_presentation)
    return archive_issuance.snapshot(
        root,month,today,edition_store=archive_edition_files,read_queue=review_queue_file.load_queue,
        materialize=materialize,
        now=datetime.now,find_archive=formal_archive,calendar=calendar_period,require_write=require_write,
    )


def replay_statements(adir):
    return archive_issuance.replay_statements(adir,read_edition=read_verified_edition,materialize=_statements)


def revise_candidate_presentation(root, month, before, *, facts, comparison, digest):
    def render(frozen, manifest, saved, scope):
        payload, _ = archive_issuance.render_frozen(frozen, manifest, saved, materialize=_statements,
                                                   replacement_scope=scope)
        return payload

    target = archive_edition_files.publish_frozen_presentation(
        root, month, before, facts=facts, comparison=comparison, render=render, digest=digest, now=datetime.now)
    replay_statements(target)
    return target.name


def finalize_candidate_prior_error(root, origin, record):
    ""
    from core.adapters.material_prior_error_records import append_candidate
    from core.application.month_issue import notes_report_path
    from core.notes import build
    from core.contracts.errors import CorrectionError

    def notes_for(frozen, month):
        return build(frozen, month, _load_entries(frozen), files=archive_edition_files.notes_inputs)

    for period in record['months']:
        month, old = period['month'], period['before_archive']
        read_verified_edition(archive_dir(origin, month, old))
    evidence = append_candidate(root, record)
    output = []
    for period in record['months']:
        month, new = period['month'], period['after_archive']
        notes = archive_edition_files.freeze_candidate_notes(
            root, origin, month, new, evidence, make_notes=notes_for,
            notes_path=notes_report_path(root, month), replay=replay_statements,
        )
        items = [item for section in notes['sections'] for item in section['items']
                 if item['kind'] == 'material_prior_error' and item['id'] == record['id']]
        if len(items) != 1:
            raise CorrectionError(f'{month} 的候选发行缺少重大前期差错附注。',
                                  code='candidate_incomplete', status=409)
        output.append(dict(month=month, before_archive=period['before_archive'], after_archive=new, items=items))
    return output
