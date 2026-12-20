"""Publish one account registration or native statement under the physical workspace lock."""
import base64
import errno
import json
from hashlib import sha256
import os
from pathlib import Path
import re
import tempfile

import yaml

from core.adapters import json_files, root_lock
from core.adapters.upload_files import file_snapshot, upload_receipts, visible_files
from core.contracts.errors import WalletError
from core.contracts.operation_paths import UPLOAD_MANIFEST
from core.contracts.period import MONTH
from core.contracts.source_evidence import digest

RECEIPTS = 'config/statement-registrations.json'
JOURNAL = 'config/.statement-registration.json'
ACCOUNT = ('accounts.bean', 'config/accounts-registry.yaml', 'config/setup.yaml',
           'config/n26-statement.json', 'config/community-statements.json')
INPUTS = (*ACCOUNT, 'config/deleted-accounts.yaml', 'config/delete-journal.yaml',
          'config/initialization.json', 'config/policy.yaml', 'config/policy-changes.yaml')
NATIVE = ('hsbc', 'za', 'boc', 'n26')
STALE = '账户或原件状态已变化，请刷新后核对。'


def _check(ok):
    if not ok:
        raise WalletError(STALE, 'file', 409)


def _locked(root):
    _check(root_lock.is_held(os.path.normcase(str(root.resolve()))))


def _file(root, name):
    path = root / name
    _check(path.resolve() == path and path.is_relative_to(root) and not path.is_symlink()
           and (not path.exists() or (path.is_file() and path.stat().st_nlink == 1)))
    return path


def _read(root, name):
    path = _file(root, name)
    return path.read_bytes() if path.exists() else None


def _hash(value):
    return sha256(value).hexdigest() if value is not None else None


def receipts(root):
    try:
        doc = json_files.read_json(_file(Path(root).resolve(), RECEIPTS), {'version': 1, 'files': {}})
        _check(isinstance(doc, dict) and set(doc) == {'version', 'files'} and doc['version'] == 1 and isinstance(doc['files'], dict))
        for key, row in doc['files'].items():
            _check(re.fullmatch('[a-f0-9]{64}', key) and re.fullmatch('acct-[0-9]{4,}', row['account_id'])
                   and row['channel'] in (*NATIVE, 'csv_local') and MONTH.fullmatch(row['month']))
        return doc
    except (ValueError, KeyError, TypeError, OSError, RecursionError):
        raise WalletError(STALE, 'file', 409) from None


def native_channels(root):
    return {r['account_id']:r['channel'] for r in receipts(root)['files'].values() if r['channel'] in NATIVE}


def check_duplicate(root, checksum, size, *, owner=None):
    """The same bytes may cover two months of one account, never two registrations."""
    original = receipts(root)['files'].get(checksum)
    if original and original['account_id'] != owner:
        raise WalletError('已接收过这份账单，请核对原账户。', 'file', 409)
    imports = root / 'imports'
    _check(imports.resolve() == imports)
    for folder in imports.iterdir() if imports.exists() else ():
        if not MONTH.fullmatch(folder.name):
            continue
        _check(folder.is_dir() and not folder.is_symlink())
        month = upload_receipts(folder)
        _check(month is not None)
        for name, item in month.items():
            _check(isinstance(item, dict) and isinstance(item.get('history', []), list))
            if owner and item.get('source_account_id') == owner:
                continue
            for record in [item, *item.get('history', [])]:
                _check(isinstance(record, dict))
                if record.get('sha256') == checksum:
                    raise WalletError('已接收过这份账单，请核对原账户。', 'file', 409)
        for file in visible_files(folder):
            if owner and month.get(file.name, {}).get('source_account_id') == owner:
                continue
            if (file.suffix.lower() in ('.csv', '.pdf')
                    and file.stat().st_size == size and file_snapshot(file)[1] == checksum):
                raise WalletError('已接收过这份账单，请核对原账户。', 'file', 409)


def _allowed(month, name):
    if name in (*ACCOUNT, RECEIPTS):
        return True
    prefix = f'imports/{month}/'
    if not name.startswith(prefix):
        return False
    leaf = name[len(prefix):]
    return leaf == UPLOAD_MANIFEST or re.fullmatch(
        r'(?:csv_local-acct-[0-9]{4,}-' + month + r'\.csv|(?:hsbc|boc|za|n26)(?:-acct-[0-9]{4,})?-' + month + r'\.pdf)', leaf)


def _replace(target, data):
    if target.name == 'accounts.bean' and os.name == 'posix':
        from core.adapters.storage_atomic import replace_bytes
        replace_bytes(target, data, mode_policy='preserve-posix')
    else:
        json_files.atomic_bytes(target, data)


def recover(root):
    """Rollback only known targets still matching this exact interrupted publication."""
    root = Path(root).resolve()
    _locked(root)
    path = _file(root, JOURNAL)
    if not path.exists():
        return
    try:
        doc = json_files.read_json(path)
        month, files = doc['month'], doc['files']
        created = doc['created_month']
        _check(MONTH.fullmatch(month) and isinstance(files, dict) and type(created) is bool
               and doc['proof'] == digest([str(root), month, files, created]))
        changes = []
        for name, row in files.items():
            _check(_allowed(month, name))
            before = base64.b64decode(row['before'], validate=True) if row['before'] is not None else None
            actual = _hash(_read(root, name))
            _check(actual in (_hash(before), row['after']))
            if actual != _hash(before):
                changes.append((name, before, actual))
        for name, before, actual in reversed(changes):
            _check(_hash(_read(root, name)) == actual)
            target = _file(root, name)
            if before is None:
                target.unlink()
            else:
                _replace(target, before)
        if created:
            directory = root/'imports'/month
            _check(directory.resolve() == directory)
            try:
                directory.rmdir()
            except OSError as exc:
                if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                    raise
        path.unlink()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise WalletError('上次添加未完成，无法安全恢复，请保留原件。', 'file', 409) from None


def _publish(root, month, before, outputs):
    _locked(root)
    journal = _file(root, JOURNAL)
    _check(not journal.exists())
    files = {}
    for name, data in outputs.items():
        _check(_allowed(month, name) and _read(root, name) == before[name])
        if data != before[name]:
            old = before[name]
            files[name] = dict(before=base64.b64encode(old).decode() if old is not None else None, after=_hash(data))
    created = not (root/'imports'/month).exists()
    json_files.atomic_json(journal, dict(month=month, files=files, created_month=created,
                                        proof=digest([str(root), month, files, created])))
    try:
        for name in files:
            target = _file(root, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            _check(_read(root, name) == before[name])
            _replace(target, outputs[name])
        _check(all(_read(root, name) == data for name, data in outputs.items()))
        journal.unlink()
    except BaseException:
        recover(root)
        raise


def commit(root, month, channel, data, run, *, target=None, recheck):
    """Run normal writers on a disposable candidate. Only explicitly admitted files can leave it."""
    from core import facts
    _locked(root)
    folder = f'imports/{month}/'
    manifest = folder + UPLOAD_MANIFEST
    before = {name: _read(root, name) for name in (*INPUTS, manifest, RECEIPTS)}
    old = upload_receipts(root / folder)
    _check(old is not None)
    if before[manifest] is not None:
        _check(set(yaml.safe_load(before[manifest])) == {'version', 'files'})
    if before['config/accounts-registry.yaml'] is not None:
        from core.adapters.account_registry_file import read_registry
        registered = read_registry(root)
        _check(registered and isinstance(registered.get('accounts'), list))
        ids = [r.get('id') if isinstance(r, dict) else None for r in registered['accounts']]
        _check(all(isinstance(i, str) and re.fullmatch('acct-[0-9]{4,}', i) for i in ids)
               and len(set(ids)) == len(ids))
    with tempfile.TemporaryDirectory(prefix='incake-registration-') as directory:
        stage = Path(directory).resolve()
        (stage / 'ledger').mkdir()
        (stage / folder).mkdir(parents=True)
        for name in (*INPUTS, manifest):
            if before[name] is not None:
                (stage/name).parent.mkdir(exist_ok=True, parents=True)
                (stage/name).write_bytes(before[name])
        version = None
        if target:
            _check(_allowed(month, folder+target))
            previous = _read(root, folder+target)
            before[folder+target] = previous
            if previous is not None:
                (stage/folder/target).write_bytes(previous)
                version = file_snapshot(stage/folder/target)[0]['version']
        owner = run(stage, version)
        _check(re.fullmatch('acct-[0-9]{4,}', owner))
        paths = visible_files(stage / folder)
        _check(len(paths) == 1 and paths[0].read_bytes() == data)
        name = paths[0].name
        _check(_allowed(month, folder+name) and (not target or name == target))
        if not version:
            _check(_read(root, folder+name) is None and name not in old)
            before[folder+name] = None
        receipts_after = upload_receipts(stage / folder)
        _check(receipts_after and name in receipts_after)
        receipt = receipts_after[name]
        _check(receipt.get('sha256') == _hash(data) and receipt.get('source_account_id') == owner)
        _check({k:v for k,v in receipts_after.items() if k != name} == {k:v for k,v in old.items() if k != name})
        recheck()
        _check(all(_read(root, key) == value for key, value in before.items()))
        for leaf in (manifest, folder+name, 'facts.seq'):
            _check(_read(root, leaf+'.part') is None)
        _file(root, 'facts.seq')
        _check(_read(root, 'facts.seq.lock') is None)
        receipt['seq'] = facts.next_seq(root)
        outputs = {manifest: yaml.safe_dump(dict(version=1, files=receipts_after), allow_unicode=True,
                                           sort_keys=False).encode(), folder+name: data}
        if not target:
            for key in ACCOUNT:
                content = _read(stage, key)
                if content != before[key]:
                    _check(content is not None)
                    outputs[key] = content
            doc = receipts(root)
            doc['files'][_hash(data)] = dict(month=month, channel=channel, account_id=owner)
            outputs[RECEIPTS] = json.dumps(doc, sort_keys=True).encode()
        _publish(root, month, before, outputs)
        return owner
