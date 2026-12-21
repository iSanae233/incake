"""Offline acceptance with no installed book, saved credential or network."""
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

from flask import Flask
import pytest

from core import workspaces, secretbox_macos as mac
from core.composition import desktop_upgrade as upgrade
from core.composition.desktop_selection import DesktopSelection
from core.composition.device_appearance import DeviceAppearance
from core.composition.app_updates import UpdateCheck, latest_version, version_key
from scripts import api_ops


@pytest.fixture
def books(data_home):
    main = workspaces.scaffold(data_home / 'ledgers/main', policy_template=workspaces.POLICY_TEMPLATE)
    workspaces.register_main(main, home=data_home)
    for name in ('Family', 'Second', '家庭', '家庭'):
        workspaces.create_ledger(name, home=data_home)
    app = Flask(__name__)
    api_ops.register(app, main, scripts_root=main)
    app.config.update(INCAKE_REQUIRE_SCOPE=True, INCAKE_SELECTION=DesktopSelection(data_home))
    return app


def choose(client, lid):
    return client.post('/api/workspace', json={'id': lid})


def state(client):
    return client.get('/api/workspaces')


@pytest.mark.parametrize("theme", ["light", "dark", "system"])
def test_desktop_appearance_survives_restart(tmp_path, theme):
    prefs = DeviceAppearance(tmp_path)
    assert prefs.read() == {"locale": "zh-CN", "theme": "light"}
    saved = {"locale": "en", "theme": theme}
    assert prefs.save(saved) == saved
    fresh = DeviceAppearance(tmp_path)
    assert fresh.read() == saved
    assert fresh.save({**saved, "theme": "unknown"}) is None
    assert fresh.read() == saved


def test_restart_rename_same_names_demo_and_two_users(books, data_home, tmp_path):
    client = books.test_client()
    assert state(client).json['current'] == 'main'
    for lid in ('family', 'ledger', 'second', 'ledger-2'):
        assert choose(client, lid).status_code == 200
        assert state(books.test_client()).json['current'] == lid
    workspaces.rename('ledger-2', 'Renamed')
    assert state(books.test_client()).json['current'] == 'ledger-2'
    demo = data_home / 'ledgers/main/demo'
    demo.mkdir()
    (demo / 'main.bean').touch()
    assert choose(client, 'demo').status_code == 200
    assert state(books.test_client()).json['current'] == 'ledger-2'
    other = tmp_path / 'other'
    another = workspaces.scaffold(other / 'ledgers/main', policy_template=workspaces.POLICY_TEMPLATE)
    workspaces.register_main(another, home=other)
    assert DesktopSelection(other).restore(workspaces) is None
    registry = SimpleNamespace(get=lambda lid: workspaces.get(lid, home=other))
    assert DesktopSelection(other).restore(registry) == 'main'


def test_stale_book_blocks_until_explicit_choice(books, data_home):
    c = books.test_client()
    assert choose(c, 'family').status_code == 200
    headers = {'X-Incake-Workspace': state(c).headers['X-Incake-Workspace']}
    target = data_home / 'ledgers/family'
    target.rename(data_home / 'parked')
    for missing in (True, False):
        if not missing:
            shutil.copytree(data_home / 'parked', target)
        for fresh in (c, books.test_client()):
            assert state(fresh).headers['X-Incake-Workspace'] == 'unavailable'
            assert fresh.get('/api/setup').status_code == 409
            assert fresh.post('/api/entries', json={}, headers=headers).status_code == 409
    assert choose(c, 'main').status_code == 200
    assert state(books.test_client()).json['current'] == 'main'


def test_deleted_recreated_name_is_new_identity(books, data_home):
    c = books.test_client()
    assert choose(c, 'second').status_code == 200
    original = c.get_cookie('incake_book').value
    workspaces.unregister('second', delete_dir=True)
    workspaces.create_ledger('Second')
    assert state(c).headers['X-Incake-Workspace'] == 'unavailable'
    assert choose(c, 'second').status_code == 200
    assert c.get_cookie('incake_book').value != original
    assert (data_home / 'trash/second-1/main.bean').is_file()


def test_unavailable_book_is_listed_and_bad_preference_recoverable(books, data_home):
    (data_home / 'ledgers/family/config/policy.yaml').unlink()
    (data_home / 'desktop-selection.json').write_text('broken')
    c = books.test_client()
    r = state(c)
    assert r.headers['X-Incake-Workspace'] == 'unavailable'
    assert not next(x['exists'] for x in r.json['workspaces'] if x['id'] == 'family')
    assert choose(c, 'family').status_code == 409
    assert choose(c, 'main').status_code == 200
    assert state(c).json['current'] == 'main'


@pytest.mark.parametrize('failure', ['busy', 'interrupted', 'space', 'edited', 'unavailable', 'link', 'newer'])
def test_migration_does_not_publish_partial_data(books, data_home, failure, monkeypatch):
    def step(book):
        (book / 'extra').touch()
        if book.name == 'family':
            if failure == 'interrupted':
                raise RuntimeError('interrupted')
            if failure == 'edited':
                (book / 'accounts.bean').write_text('changed')
    if failure == 'space':
        monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(free=1))
    elif failure == 'busy':
        p = data_home / 'ledgers/family/runs/.lock'
        p.parent.mkdir(exist_ok=True)
        p.touch()
    elif failure == 'unavailable':
        (data_home / 'ledgers/second/main.bean').unlink()
    elif failure == 'newer':
        (data_home / upgrade.MARKER).write_text('{"schema":3}')
    elif failure == 'link':
        (data_home / 'bad').symlink_to(data_home / 'ledgers/main')
        with pytest.raises(ValueError):
            upgrade.prepare(data_home, target=2, steps={1:step})
        return
    before = upgrade.inventory(data_home)
    with pytest.raises((OSError, ValueError, RuntimeError)):
        upgrade.prepare(data_home, target=2, steps={1:step})
    assert before == upgrade.inventory(data_home)


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS atomic directory exchange')
def test_upgrade_restores_all_books_and_rejects_bad_backup(books, data_home):
    assert choose(books.test_client(), 'second').status_code == 200
    assert upgrade.prepare(data_home) is None
    before = upgrade.inventory(data_home)
    folder = upgrade.prepare(data_home, target=2, steps={1:lambda b: (b / 'extra').touch()})
    assert upgrade.schema(data_home) == 2
    assert state(books.test_client()).json['current'] == 'second'
    assert all((path / 'extra').exists() for path in upgrade.registered(data_home).values())
    with pytest.raises(ValueError):
        upgrade.restore(data_home, folder)
    data_home.rename(folder / 'new')
    upgrade.restore(data_home, folder)
    assert upgrade.inventory(data_home) == before
    data_home.rename(folder / 'restored')
    (folder / 'backup/registry.yaml').write_text('broken')
    with pytest.raises(ValueError):
        upgrade.restore(data_home, folder)
    assert not data_home.exists()


def release(version):
    return dict(draft=False, prerelease='beta' in version, tag_name='v'+version,
                assets=[dict(name=n, state='uploaded') for n in
                        ('SHA256SUMS', f'incake-{version}-macos-arm64.zip')])


def test_version_channels_and_bad_assets():
    versions = ['0.1.0-beta.4.1', '0.1.0-beta.4.10', '0.1.0-beta.5', '0.1.0', '0.2.0-beta.1']
    assert sorted(versions[::-1], key=version_key) == versions
    rows = [release(v) for v in versions]
    rows += [dict(release('1.0.0'), draft=True), dict(release('2.0.0'), assets=[]), release('1.0.0/url')]
    assert latest_version(versions[0], lambda _: rows) == versions[-1]
    assert latest_version('0.1.0', lambda _: rows) == '0.1.0'
    assert latest_version(versions[0], lambda page: rows[:1]*100 if page == 1 else rows) == versions[-1]


def test_daily_and_manual(tmp_path, monkeypatch):
    (tmp_path/'installation.json').write_text('{"version":"0.1.0-beta.4.1"}')
    requests = []
    clock = [100000]
    def source(page):
        requests.append(page)
        if len(requests) == 1:
            raise TimeoutError()
        return [release('0.1.0-beta.4.10')]
    def call(action):
        return UpdateCheck(tmp_path, tmp_path, source=source, now=lambda:clock[0]).call(action)
    assert call('status')['automatic'] and not requests
    assert call('auto')['failed']
    call('auto')
    assert len(requests) == 1
    assert call('check')['latest'] == '0.1.0-beta.4.10'
    call('disable')
    clock[0] += 86401
    call('auto')
    assert len(requests) == 2
    call('enable')
    call('auto')
    assert len(requests) == 3
    opened = []
    monkeypatch.setattr('webbrowser.open', lambda url: opened.append(url) or True)
    assert not call('open')['failed'] and opened[0].endswith('/releases/tag/v0.1.0-beta.4.10')
    assert call('https://invalid.example') is None


def test_credential_query_separation_and_denial(monkeypatch):
    sec = SimpleNamespace(kSecClass=1, kSecClassGenericPassword=2, kSecAttrService=3, kSecAttrAccount=4,
        kSecAttrSynchronizable=5, kSecReturnData=6, kSecMatchLimit=7, kSecMatchLimitOne=8,
        kSecUseAuthenticationUI=9, kSecUseAuthenticationUIFail=10, errSecSuccess=0,
        errSecItemNotFound=-25300, errSecInteractionNotAllowed=-25308)
    with pytest.raises(mac.SecretboxError):
        mac._query(sec, 'foreign')
    monkeypatch.setattr(mac, 'READ_SERVICES', (mac.SERVICE, 'test.legacy'))
    assert mac._query(sec, 'test.legacy')[3] == 'test.legacy'
    with pytest.raises(mac.SecretboxError):
        mac._key_bytes(sec, 'test.legacy', create=True)
    for status in (-25300, -25308, -25293):
        sec.SecItemCopyMatching = lambda *args: (status, None)
        with pytest.raises(mac.SecretboxError):
            mac._key_bytes(sec, mac.SERVICE, create=False)
