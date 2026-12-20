"""Synthetic, offline revision gate checks. No installed bundle or user data."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from tools import macos_revision_gate as rev


def desktop(version, checksum):
    name = f'incake-{version}-macos-arm64.zip'
    return dict(tag_name='v' + version, draft=False, assets=[asset(name, 123, 100, checksum, version)])


def asset(name, key, size, checksum, version=rev.VERSION):
    return dict(name=name, id=key, size=size, digest='sha256:' + checksum, state='uploaded',
                browser_download_url=f'{rev.gate.RELEASES}/download/v{version}/{name}')


def releases():
    earlier = [desktop(v, sha) for v, sha in rev.EARLIER.items()]
    return [dict(tag_name=rev.TAG, draft=False, id=rev.RELEASE_ID, prerelease=True,
                 assets=[asset(n, *m) for n, m in rev.PRESERVED.items()]), *earlier]


@pytest.mark.parametrize('change', ['tag', 'hidden', 'missing', 'newer', 'other', 'id', 'digest',
                                    'size', 'browser_download_url', 'state', 'duplicate'])
def test_public_tag_and_prior_attachments_are_not_replaceable(change):
    rows = releases()
    commit = rev.ORIGINAL_COMMIT

    def check():
        rev.check_remote(reader=lambda n: rows, tag_reader=lambda: commit)

    check()
    # The ordinary gate must still reject this already-released candidate.
    with pytest.raises(RuntimeError, match='not newer'):
        rev.gate.history(rev.VERSION, lambda n: rows)
    if change == 'tag':
        commit = 'a' * 40
    elif change == 'hidden':
        rows[0]['draft'] = True
    elif change == 'missing':
        rows.pop()
    elif change == 'newer':
        rows.append(desktop('1.0.0', 'a' * 64))
    elif change == 'other':
        rows[1]['assets'][0]['digest'] = 'sha256:' + '0' * 64
    elif change == 'duplicate':
        rows[0]['assets'].append(rows[0]['assets'][0])
    else:
        rows[0]['assets'][0][change] = 'changed'
    with pytest.raises(RuntimeError):
        check()


def test_publication_is_append_only():
    rows = releases()
    extra = {}
    for i, name in enumerate([rev.APP, rev.MCP, rev.SOURCE, rev.SUMS]):
        digest = str(i) * 64
        extra[name] = (None, 123, digest)
        rows[0]['assets'].append(asset(name, 1000 + i, 123, digest))
    rev.check_remote(extra, reader=lambda _: rows, tag_reader=lambda: rev.ORIGINAL_COMMIT)
    rows[0]['assets'][1]['id'] += 1
    with pytest.raises(RuntimeError):
        rev.check_remote(extra, reader=lambda _: rows, tag_reader=lambda: rev.ORIGINAL_COMMIT)


def fake_app(path, version, code):
    app = path / 'incake.app'
    res = app / 'Contents/Resources'
    res.mkdir(parents=True)
    (res / 'installation.json').write_text(json.dumps(dict(version=version)))
    (res / 'mcp-compatibility.json').write_text('{}')
    (res / 'payload').write_text(code)
    return app


def fake_host(module, monkeypatch):
    monkeypatch.setattr(module, 'sys', SimpleNamespace(platform='darwin', path=[]))
    monkeypatch.setattr(module, 'platform', SimpleNamespace(machine=lambda: 'arm64'))


def test_all_paths_include_both_same_number_predecessors(tmp_path, monkeypatch):
    mx = rev.matrix
    fake_host(mx, monkeypatch)
    monkeypatch.setattr(mx.upgrade, 'verify_app', lambda *_: None)
    earlier = [fake_app(tmp_path / v, v, v) for v in rev.EARLIER]
    a, b, c = [fake_app(tmp_path / key, rev.VERSION, key) for key in ('initial', 'current', 'revision')]
    paths = [*earlier, a, b, c]
    fingerprints = {p: mx.upgrade.app_fingerprint(p) for p in paths}
    seen = []
    monkeypatch.setattr(mx, 'exercise', lambda builds, **kw: seen.append([p for _, p in builds]))
    mx.revision_matrix(earlier, [a, b], c, rev.VERSION, fingerprints)
    assert seen == [paths, *[[p, c] for p in paths[:-1]]]
    with pytest.raises(RuntimeError, match='out-of-order'):
        mx.matrix(paths)
    for prior, tail in [(earlier[::-1], [a, b]), (earlier, [b]), (earlier, [a, a])]:
        with pytest.raises(RuntimeError):
            mx.revision_matrix(prior, tail, c, rev.VERSION, fingerprints)
    (c / 'Contents/Resources/payload').write_text('current')
    with pytest.raises(RuntimeError, match='source changed'):
        mx.revision_matrix(earlier, [a, b], c, rev.VERSION, fingerprints)


@pytest.mark.parametrize('change', ['', 'same', 'installation', 'rollback', 'replay'])
def test_same_number_rollback_uses_physical_identity(tmp_path, monkeypatch, change):
    up = rev.gate.upgrade
    fake_host(up, monkeypatch)
    old, new = [fake_app(tmp_path / key, rev.VERSION, key) for key in ('old', 'new')]
    if change == 'same':
        (new / 'Contents/Resources/payload').write_text('old')
    pins = {p: up.app_fingerprint(p) for p in (old, new)}
    seen = []

    def copy(command, **kwargs):
        assert command[0] == '/usr/bin/ditto' and kwargs['check']
        source, app = command[1:]
        if change == 'installation' and seen == ['old']:
            source = old
        if change == 'rollback' and seen == ['old', 'new']:
            source = new
        shutil.copytree(source, app)

    def probe(app, home, version, baseline):
        seen.append((app / 'Contents/Resources/payload').read_text())
        return {'net': 'changed' if change == 'replay' and len(seen) == 3 else 'fixture'}

    monkeypatch.setattr(up, 'subprocess', SimpleNamespace(run=copy))
    monkeypatch.setattr(up, 'seed', lambda *_: 'baseline')
    monkeypatch.setattr(up, 'verify_app', lambda *_: None)
    monkeypatch.setattr(up, 'check_installed', probe)
    with pytest.raises(RuntimeError, match='identical builds'):
        up.exercise(old, new)
    if change:
        with pytest.raises(RuntimeError):
            up.revision_roundtrip(old, new, rev.VERSION, pins)
    else:
        up.revision_roundtrip(old, new, rev.VERSION, pins)
        assert seen == ['old', 'new', 'old']


def fake_pair(digest):
    checks = [dict(access=access, tools=len(tools), cash_summary='ok', formal='v1',
                   stale_connection='installation_changed') for access, tools in rev.SCOPES.items()]
    return dict(ok=True, app_version=rev.VERSION, sdk_sha256=rev.pair.SDK_TREE,
                protocol=rev.PROTOCOL, sha256=digest, entry_checks=checks, checks=checks)


def assets(tmp_path, monkeypatch):
    old, published, candidate = [tmp_path / k for k in ('cache', 'prior', 'candidate')]
    for folder in old, published, candidate:
        folder.mkdir()
    files = rev.frozen_files()
    for name in files:
        file = (published if name.startswith('published/') else old) / Path(name).name
        file.write_text(name)
        files[name] = rev.digest(file)
    monkeypatch.setattr(rev, 'frozen_files', lambda: files.copy())
    monkeypatch.setattr(rev, 'check_remote', lambda *args: None)
    for name in rev.APP, rev.MCP:
        (candidate / name).write_bytes(name.encode())
    monkeypatch.setattr(rev, 'ORIGINAL_MCP_SHA256', rev.digest(candidate / rev.MCP))
    tools = ['macos_revision_gate', 'macos_release_gate', 'check_macos_upgrade', 'check_macos_release_matrix',
             'check_macos_native', 'check_desktop_release', 'verify_mcp_pair', 'check_csv_isolation']
    table = {}
    prefix = rev.OLD + '/'
    with ZipFile(candidate / rev.SOURCE, 'w') as z:
        z.comment = b'1' * 40
        for name in tools:
            path = f'tools/{name}.py'
            raw = (rev.ROOT / path).read_bytes()
            z.writestr(prefix + path, raw)
            table[path] = sha256(raw).hexdigest()
        z.writestr(prefix + 'packaging/mac-source-sha256.json', json.dumps(table))
    work = tmp_path / 'inputs'
    pin = rev.prepare(work, old, published, candidate, '1' * 40)
    return work, pin


@pytest.mark.parametrize('corruption', ['pin', 'app', 'source', 'control', 'history', 'published', 'redirect', 'mcp'])
def test_lock_rejects_mismatched_inputs(tmp_path, monkeypatch, corruption):
    work, pin = assets(tmp_path, monkeypatch)
    if corruption == 'pin':
        pin = '0' * 64
    elif corruption == 'redirect':
        cloned = work / 'another'
        (work / rev.MCP).rename(cloned)
        (work / rev.MCP).symlink_to(cloned)
    else:
        file = {'app': rev.APP, 'source': rev.SOURCE, 'control': 'control', 'history': 'history/' + rev.OLD_APP,
                'published': 'published/' + rev.OLD_APP, 'mcp': rev.MCP}[corruption]
        (work / file).write_text('changed')
    with pytest.raises(RuntimeError):
        rev.verify_lock(work, pin)


@pytest.mark.parametrize('failure', ['', 'headless', 'pair', 'native', 'isolation', 'modified'])
def test_only_completed_guest_checks_emit_approval(tmp_path, monkeypatch, failure):
    work, pin = assets(tmp_path, monkeypatch)
    out = tmp_path / 'results'
    fake_host(rev, monkeypatch)
    monkeypatch.setattr(rev, 'guest', lambda: dict(user='incakeqa', model='VirtualMac2,1', architecture='arm64'))
    monkeypatch.setattr(rev.gate.upgrade, 'verify_app', lambda *_: None)
    up = rev.gate.upgrade
    old = fake_app(tmp_path / 'first', rev.VERSION, 'original')
    pub = fake_app(tmp_path / 'second', rev.VERSION, 'published')
    monkeypatch.setattr(rev, 'ORIGINAL_MANIFEST', up.app_fingerprint(old))
    monkeypatch.setattr(rev, 'PUBLISHED_MANIFEST', up.app_fingerprint(pub))
    monkeypatch.setattr(rev, 'unpack', lambda path, dest, version: fake_app(dest, version, dest.name))
    steps = []

    def phase(name):
        steps.append(name)
        if failure == name:
            raise RuntimeError(name)

    def pair(app, version, sibling):
        phase('pair')
        return fake_pair(rev.digest(sibling))

    def isolation(*_):
        phase('isolation')
        if failure == 'modified':
            (work / rev.MCP).write_text('drift')

    monkeypatch.setattr(rev.pair, 'check_pair', pair)
    monkeypatch.setattr(rev.matrix, 'revision_matrix', lambda *_: phase('matrix'))
    monkeypatch.setattr(up, 'revision_roundtrip', lambda previous, *_: phase(previous.parent.name))
    monkeypatch.setattr(rev.native, 'verify', lambda previous, candidate: phase('native'))
    monkeypatch.setattr(rev, 'isolation', isolation)
    if failure not in ('', 'headless'):
        with pytest.raises(RuntimeError):
            rev.check(work, pin, out, True)
        assert not (out / 'verified.json').exists()
        return
    receipt_sha = rev.check(work, pin, out, failure != 'headless')
    expected = ['pair', 'matrix', 'original', 'published']
    if failure == 'headless':
        assert steps == expected and not (out / 'verified.json').exists()
        with pytest.raises(RuntimeError):
            rev.validate_receipt(json.loads((out / 'partial.json').read_bytes()))
        return
    assert steps == expected + ['native', 'isolation']
    receipt = out / 'verified.json'
    sums = rev.verify(work, pin, receipt, receipt_sha)
    (work / rev.SUMS).write_text(sums + '\n')
    assert rev.verify(work, pin, receipt, receipt_sha, work) == sums
    for bad in (dict(original_sha256='a' * 64), dict(native=False), dict(csv_isolation=False),
                dict(vm={'user': 'runner'}), dict(revision_checks=[]), dict(source_commit=rev.ORIGINAL_COMMIT),
                dict(mcp=fake_pair('c' * 64)), dict(lock_sha256='d' * 64)):
        changed = tmp_path / 'changed.json'
        changed.write_text(json.dumps({**json.loads(receipt.read_bytes()), **bad}))
        with pytest.raises(RuntimeError):
            rev.verify(work, pin, changed, rev.digest(changed))
