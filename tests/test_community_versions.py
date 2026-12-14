"""Synthetic statement receipts; no real account, importer process or network."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest


from core import account_identity, community_statements, source_catalogue, source_input_snapshot, source_rules
from core.adapters.extract_sections import read_extract_trailer
from core.application import account_source_selection, scoped_sources
from core.application import extraction_versions as versions
from core.contracts.source_evidence import digest
from community_fixtures import synthetic_institutions

pytestmark = pytest.mark.usefixtures("synthetic_institutions")


MONTH = '2026-01'
NORTH, SOUTH = 'csv_north_demo', 'csv_south_demo'
A, B = 'acct-0001', 'acct-0002'
START, END = MONTH + '-01', MONTH + '-31'


def receipt(account):
    span = dict(start=START, end=END)
    return dict(format_id='north-demo', mapping_revision=1, mapping_sha256='a' * 64,
                reader_version=1, schema_version='1', currency='USD', transaction_count=0,
                declared=[dict(**span, opening='0', closing='0', row=2)], observed=None,
                complete=True, gaps=[], opening='0', closing='0', file_sha256=digest(account))


@pytest.fixture
def book(tmp_path, monkeypatch):
    bindings = {(tmp_path, A): digest('first'), (tmp_path, B): digest('second')}
    release = {NORTH: 10, SOUTH: 20, 'pipeline': 1}
    saved = {}
    uploads = {}
    for account in (A, B):
        name = f'{NORTH}-{account}-{MONTH}.csv'
        uploads[account] = dict(id=NORTH, community_csv=True, name='Synthetic', account_id=account,
                                format_id='north-demo', target=name, file={'name': name},
                                statement_summary=receipt(account))

    def revision(root, month, provider, account):
        assert (month, provider) == (MONTH, NORTH)
        return bindings.get((root, account))

    monkeypatch.setattr(community_statements, 'input_revision', revision)
    monkeypatch.setattr(account_identity, 'generate', lambda root: [])
    monkeypatch.setattr(account_source_selection, 'valid_assets', lambda root: [])
    monkeypatch.setattr(versions, 'current_versions', lambda: dict(release))
    monkeypatch.setattr(source_catalogue.source_upload_state, 'state', lambda *a, **kw: dict(
        channels=list(uploads.values()), enrichment=[], unknown=[]))
    reads = SimpleNamespace(
        committed_recognition=lambda *a: ({'sources': saved}, digest(saved), {}),
        config_fingerprints=lambda root: {}, credential_fingerprint=None,
        input_fingerprints=lambda root, month, row: {
            name: uploads[row['account_id']]['statement_summary']['file_sha256'] for name in row['files']})

    def catalogue():
        rows, token, _ = source_catalogue.catalogue(tmp_path, MONTH, identify_workspace=str, reads=reads)
        return {row['account_id']: row for row in rows}, token

    return SimpleNamespace(root=tmp_path, uploads=uploads, saved=saved, release=release,
                           bindings=bindings, catalogue=catalogue)


def part(book, row, change=None):
    group = dict(channel=NORTH, name=row['files'][0], version=book.release[NORTH], entries=[],
                 statement_summary=deepcopy(row['_statement_summary']))
    groups = [group]
    if change:
        change(groups)
    result = dict(groups=groups, coverage={'kind': 'declared', 'from': START, 'to': END}, window=[])
    return scoped_sources._part(book.root, MONTH, row, book.release, credential_delivery=None,
                                source_job=lambda *a: SimpleNamespace(value=result))


def completeness(row, saved):
    return source_rules.completeness(source_rules.CompletenessInputs(
        [row], {'sources': saved}, {}, False, True, False, False, START, END, True))


def test_mapped_inputs_are_local_and_preserve_raw_file_hash(book):
    rows, _ = book.catalogue()
    for account, row in rows.items():
        assert row['status'] == 'ready'
        assert set(row['_inputs'].values()) == {digest(account), book.bindings[book.root, account]}
        bundle, failure = part(book, row)
        assert not failure and bundle['versions'] == {NORTH: 10}
        book.saved[row['id']] = bundle
    rows, token = book.catalogue()
    assert all(row['status'] == 'current' for row in rows.values())
    book.release[SOUTH] += 1
    assert book.catalogue()[1] == token
    book.bindings[book.root, A] = digest('different binding')
    rows, changed = book.catalogue()
    assert changed != token
    assert rows[A]['status'] == 'stale' and rows[B]['status'] == 'current'
    assert not completeness(rows[A], book.saved)['can_apply']
    assert rows[A]['last_success']['statement_summary'] == receipt(A)
    book.release[NORTH] += 1
    assert book.catalogue()[0][B]['status'] == 'stale'
    assert not source_input_snapshot.community_inputs(book.root / 'other', MONTH, rows[A]['files'])


def test_missing_never_ready_and_never_discards_last_success(book):
    book.uploads[B]['file'] = None
    rows, _ = book.catalogue()
    assert rows[B]['status'] == 'missing' and not rows[B]['selectable'] and not rows[B]['_inputs']
    book.saved[rows[A]['id']], _ = part(book, rows[A])
    book.uploads[A]['statement_summary']['file_sha256'] = 'e' * 64
    changed = book.catalogue()[0][A]
    assert changed['status'] == 'stale' and changed['last_success']['statement_summary'] == receipt(A)
    del book.bindings[book.root, A]
    assert not book.catalogue()[0][A]['selectable']
    del book.uploads[A]
    orphan = book.catalogue()[0][A]
    assert orphan['status'] == 'stale' and not orphan['selectable']
    assert not completeness(orphan, book.saved)['can_apply']
    assert orphan['last_success']['statement_summary'] == receipt(A)


@pytest.mark.parametrize('change', [lambda groups: groups.clear(),
                                    lambda groups: groups[0].update(version=9),
                                    lambda groups: groups[0]['statement_summary'].update(file_sha256='f' * 64),
                                    lambda groups: groups[0]['statement_summary'].update(mapping_sha256='b' * 64)])
def test_worker_cannot_publish_a_different_receipt(book, change):
    row = book.catalogue()[0][A]
    bundle, failure = part(book, row, change)
    assert bundle is None and failure['code'] == 'source_input_changed'


@pytest.mark.parametrize('declared', [False, True])
def test_summary_is_allowlisted_and_observations_do_not_fill_gaps(book, declared):
    summary = book.uploads[A]['statement_summary']
    summary.update(identity_evidence='private', account='private', complete=False,
                   observed=dict(start=START, end=END, account_id='private'),
                   gaps=[dict(start=MONTH + '-10', end=MONTH + '-20', reference='private')])
    if declared:
        summary['declared'][0].update(end=MONTH + '-09', account='private')
    else:
        summary['declared'] = []
    row = book.catalogue()[0][A]
    book.saved[row['id']], _ = part(book, row)
    row = book.catalogue()[0][A]
    success = row['last_success']
    assert 'private' not in json.dumps(success)
    assert not success['statement_summary']['complete']
    assert not success.get('reconciled')
    assert completeness(row, book.saved)['advisories'][0]['code'] == 'source_coverage_unverified'


def test_version_manifest_is_narrow_and_issued_history_is_read_only(book):
    row = book.catalogue()[0][A]
    name, = row['files']
    inputs = row['_inputs']
    manifest = versions.manifest({name: NORTH}, inputs)
    assert manifest['versions'] == {NORTH: 10, 'pipeline': 1}
    path = book.root / 'synthetic.bean'
    path.write_text(source_input_snapshot.format_extract_trailer(inputs, '0' * 16)
                    + versions.format_manifest(manifest), encoding='utf-8')
    before = path.read_bytes()
    assert read_extract_trailer(path)['inputs'] == inputs
    book.release[SOUTH] += 1
    assert not versions.check(book.root, MONTH, path)['flag']
    book.release[NORTH] += 1
    assert versions.check(book.root, MONTH, path, for_write=True)['changed'] == [NORTH]
    assert versions.check(book.root, MONTH, path, is_closed=lambda *_: True)['basis'] == 'frozen'
    assert path.read_bytes() == before


def test_legacy_source_requires_its_specific_binding_receipt(book):
    row = book.catalogue()[0][A]
    name, = row['files']
    inputs = row['_inputs']
    manifest = versions.manifest({name: NORTH}, inputs)
    prior = deepcopy(inputs)
    book.bindings[book.root, A] = digest('replacement')
    row = book.catalogue()[0][A]
    state = source_rules.source_status(row, None, row['_inputs'], {}, book.release, [name], prior, manifest, None)
    assert state['status'] == 'stale' and state['_legacy_changed']
    assert 'statement_summary' not in state['last_success']


def test_unverified_format_cannot_be_published_or_invalidate_other_manifests(book):
    row = book.catalogue()[0][A]
    name, = row['files']
    book.release[NORTH] = 0
    assert not book.catalogue()[0][A]['selectable']
    with pytest.raises(ValueError):
        versions.manifest({name: NORTH}, row['_inputs'])
    assert versions.manifest({}, {}) == {'sources': {}, 'versions': {}}
    assert versions.catalogue_versions(book.release, []) == {'pipeline': 1}


def test_whole_month_and_scoped_keep_the_same_coverage_and_binding(tmp_path, monkeypatch):
    from core import source_extract, uploads
    from core.adapters.root_lock import locked_workspace
    from core.application.statement_sources import attach_locked
    from scripts import close_month

    monkeypatch.setattr(close_month, 'ROOT', tmp_path)
    monkeypatch.setenv('LEDGER_ROOT', str(tmp_path))
    monkeypatch.setenv('LEDGER_DATA_HOME', str(tmp_path / 'data-home'))
    (tmp_path / 'config').mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'config/policy.yaml').write_text('currencies: [CNY]\nfunctional_currency: CNY\n')
    (tmp_path / 'config/rules.yaml').write_text('rules: []\n')
    (tmp_path / 'config/durables.yaml').write_text('[]\n')
    (tmp_path / 'main.bean').write_text('include "accounts.bean"\n')
    (tmp_path / 'accounts.bean').write_text(
        '2025-01-01 open Assets:Example:Bank CNY\n  cn_l1: "银行存款"\n'
        '2025-01-01 open Expenses:Uncategorized CNY\n  cn_l1: "生活费用"\n', encoding='utf-8')
    with locked_workspace(tmp_path):
        account, = [row['id'] for row in account_identity.ensure(tmp_path) if row['type'] == 'bank']
        attach_locked(tmp_path, account, dict(provider=SOUTH, identity='SYNTHETIC', start_month=MONTH))
    raw = (b'Cuenta;Divisa;Inicio;Fin;Fecha;Concepto;Cargo;Abono;Inicial;Final\n'
           b'SYNTHETIC;CNY;01/01/2026;10/01/2026;;;;;50,00;25,00\n'
           b'SYNTHETIC;CNY;;;05/01/2026;Workshop;25,00;;;\n'
           b'SYNTHETIC;CNY;20/01/2026;31/01/2026;;;;;25,00;25,00\n')
    receipt = uploads.save(tmp_path, MONTH, SOUTH, 'statement.csv', raw, account_id=account)
    close_month.stage_extract(MONTH)
    rows, revision, index = source_extract.catalogue(tmp_path, MONTH)
    assert not index
    from core.adapters.ledger_files import archive_inputs
    assert f"imports/{MONTH}/{receipt['name']}" in archive_inputs(tmp_path, (MONTH,))
    row, = [r for r in rows if r['channel_id'] == SOUTH]
    assert row['status'] == 'current', row
    summary = row['last_success']
    assert summary['statement_summary'] == receipt['statement_summary']
    assert summary['coverage']['gaps'] == [{'from': '2026-01-11', 'to': '2026-01-19'}]
    extracted = tmp_path / 'ledger' / f'extracted-{MONTH}.bean'
    assert read_extract_trailer(extracted)['inputs'].items() >= row['_inputs'].items()
    close_month.stage_extract(MONTH, {'source_ids': [row['id']], 'revision': revision})
    rows, prior, index = source_extract.catalogue(tmp_path, MONTH)
    scoped, = [r for r in rows if r['channel_id'] == SOUTH]
    assert scoped['status'] == 'current' and scoped['last_success'] == summary
    assert index['sources'][row['id']]['coverage'] == summary['coverage']
    assert read_extract_trailer(extracted)['inputs'].items() >= row['_inputs'].items()
    snapshot = extracted.read_bytes()

    # The same original is still on disk. A reader change alone invalidates
    # the selection and the pending write, leaving the published result intact.
    from core.adapters import community_catalog
    from core.contracts.errors import CorrectionError
    monkeypatch.setattr(community_catalog, 'READER', community_catalog.READER + 1)
    rows, after, _ = source_extract.catalogue(tmp_path, MONTH)
    stale, = [r for r in rows if r['channel_id'] == SOUTH]
    assert stale['status'] == 'stale' and not stale['selectable']
    assert after != prior and stale['last_success'] == summary
    with pytest.raises(CorrectionError):
        source_extract.validate_scope(tmp_path, MONTH, {'source_ids': [row['id']], 'revision': prior})
    assert versions.check(tmp_path, MONTH, for_write=True)['changed'] == [SOUTH]
    assert versions.check(tmp_path, MONTH, is_closed=lambda *_: True)['basis'] == 'frozen'
    assert extracted.read_bytes() == snapshot


def test_damaged_saved_coverage_blocks_only_its_source(book):
    for row in book.catalogue()[0].values():
        book.saved[row['id']], _ = part(book, row)
    first = book.catalogue()[0][A]
    group = book.saved[first['id']]['groups'][0]
    group['statement_summary']['declared'][0]['end'] = 'invalid'
    rows, _ = book.catalogue()
    assert rows[A]['status'] == 'stale' and rows[A]['selectable']
    assert not completeness(rows[A], book.saved)['can_apply']
    assert 'statement_summary' not in rows[A]['last_success']
    assert rows[B]['status'] == 'current'
    assert rows[B]['last_success']['coverage']['gaps'] == []
