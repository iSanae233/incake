"""Seven-output durable-before protocol, explicitly invoked under caller lock.

The caller owns financial qualification, root locking and authority. Recovery
does not read or infer business inputs, and is never invoked by a query.
History is retained. A failed/unknown publication always leaves its registered op.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import uuid

from core.adapters import posix_file_metadata as metadata
from core.adapters.storage_atomic import AtomicReplaceError, replace_bytes
from core.contracts.errors import ApplyCapabilityError, ApplyRecoveryError
from core.contracts.operation_paths import APPLY_EPOCH, APPLY_HISTORY, APPLY_PENDING_PREFIX


DARWIN_PROTOCOL = 'apply-before-v1'


LEGACY_MARKERS = tuple(('入账尚未完成，请重新入账。' + ending).encode('utf-8')
                       for ending in ('\n', '\r\n'))


class LegacyApplyPending(ApplyRecoveryError):
    """No original before exists. Explicit qualified rebuild required."""


class ApplyPending(ApplyRecoveryError):
    pass


@dataclass(frozen=True)
class ApplyStatus:
    state: str
    apply_id: str | None = None
    facts: tuple[tuple[str, str], ...] = ()


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _encode(data):
    return base64.b64encode(data).decode('ascii')


def _decode(text):
    return base64.b64decode(text, validate=True)


def _state_hash(value):
    body = {k: v for k, v in value.items() if k != 'state_sha256'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _payload(data, info):
    value = dict(data=_encode(data), sha256=hashlib.sha256(data).hexdigest(),
                 size=len(data), **info)
    value['state_sha256'] = _state_hash(value)
    return value


def _bytes(value):
    return _decode(value['data'])


def _equal(a, b, *, times=False, metadata_fields=('mode', 'uid', 'gid', 'acl', 'mtime_ns')):
    if a is None or b is None:
        return a is b
    return a['data'] == b['data'] and all(
        a[key] == b[key] for key in metadata_fields if times or key != 'mtime_ns')


class DarwinCapability:
    """Native W2 permission rules and unchanged v1 persistence."""

    protocol = DARWIN_PROTOCOL
    metadata_fields = frozenset({'mode', 'uid', 'gid', 'acl', 'mtime_ns'})

    @staticmethod
    def binding(root):
        return {}

    @staticmethod
    def mkdir(path):
        path.mkdir(mode=0o700)
        _sync(path.parent)

    @staticmethod
    def write_control(path, data):
        replace_bytes(path, data, mode_policy='preserve-posix', sync_directory=True)

    @staticmethod
    def replace_staged(temporary, path):
        os.replace(temporary, path)

    @staticmethod
    def remove(path, *, missing_ok):
        path.unlink(missing_ok=missing_ok)

    @staticmethod
    def sync_namespace(directory):
        _sync(directory)

    def make_value(self, path, data, origin, mtime_ns=None):
        if origin is None:
            with self.stage(path, None) as (_, st):
                info = dict(mode=0o600, uid=st.st_uid, gid=st.st_gid,
                            acl=_encode(metadata.empty_acl()))
        else:
            info = {k: origin[k] for k in self.metadata_fields}
        info['mtime_ns'] = time.time_ns() if mtime_ns is None else mtime_ns
        return _payload(data, info)

    @staticmethod
    def validate_metadata(value):
        acl = _decode(value['acl'])
        # Darwin external kauth_filesec. Check bounds before passing any
        # persisted ACL to Apple's size-less import routine.
        empty = metadata.empty_acl()
        count = int.from_bytes(acl[36:40], 'big')
        if (len(empty) != 44 or len(acl) < 44 or acl[:4] != empty[:4] or count > 128
                or len(acl) != 44 + count * 24):
            raise ValueError('unsupported Darwin external ACL encoding')
        for key in ('mode', 'uid', 'gid'):
            if type(value[key]) is not int or value[key] < 0:
                raise ValueError('invalid metadata integer')
        if value['mode'] > 0o7777 or value['uid'] != os.geteuid():
            raise ValueError('unsupported mode/owner')

    def require(self):
        try:
            metadata.empty_acl()
        except OSError as exc:
            if exc.errno == errno.ENOTSUP:
                raise ApplyCapabilityError('native apply metadata is unavailable') from exc
            raise

    def capture(self, path):
        self.require()
        try:
            before = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(before.st_mode) or getattr(before, 'st_flags', 0):
            raise ApplyRecoveryError(f'unsupported file type/flags: {path}')
        if before.st_uid != os.geteuid():
            raise ApplyRecoveryError(f'owner mismatch: {path}')
        metadata.require_no_special_xattrs(path)
        acl = metadata.read_acl(path)
        data = path.read_bytes()
        after = path.lstat()
        if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ApplyRecoveryError(f'file changed during read: {path}')
        return _payload(data, dict(mode=stat.S_IMODE(before.st_mode), uid=before.st_uid,
                                  gid=before.st_gid, acl=_encode(acl), mtime_ns=before.st_mtime_ns))

    @contextmanager
    def stage(self, path, value):
        """Fully validate and fsync a prospective file without changing target."""
        self.require()
        fd, name = tempfile.mkstemp(prefix=path.name + '.apply-', dir=path.parent)
        temporary = Path(name)
        try:
            st = os.fstat(fd)
            metadata.require_no_special_xattrs(temporary)
            if getattr(st, 'st_flags', 0) or st.st_uid != os.geteuid():
                raise ApplyRecoveryError('unsupported staged owner/flags')
            if value is None:
                if metadata.has_entries(metadata.read_fd_acl(fd)):
                    raise ApplyRecoveryError('new file inherits ACL')
            elif (st.st_uid, st.st_gid) != (value['uid'], value['gid']):
                raise ApplyRecoveryError('staged owner/group differs')
            metadata.set_fd_acl(fd, metadata.empty_acl())
            if value is not None:
                data = _bytes(value)
                with os.fdopen(fd, 'wb', closefd=False) as out:
                    if out.write(data) != len(data):
                        raise OSError(errno.EIO, 'short apply write')
                    out.flush()
                os.fchmod(fd, value['mode'])
                metadata.set_fd_acl(fd, _decode(value['acl']))
                os.utime(fd, ns=(value['mtime_ns'], value['mtime_ns']))
                final = os.fstat(fd)
                if stat.S_IMODE(final.st_mode) != value['mode'] or final.st_mtime_ns != value['mtime_ns']:
                    raise ApplyRecoveryError('staged metadata read-back differs')
            os.fsync(fd)
            yield temporary, st
        finally:
            os.close(fd)
            temporary.unlink(missing_ok=True)


def require_settled(root):
    """Read-only proof that no apply history or publication fence is still active."""
    root = Path(root).resolve()
    if any((root / 'ledger').glob(APPLY_PENDING_PREFIX + '*')):
        raise ApplyRecoveryError('入账存在待恢复标记')
    states = {}
    try:
        history = root / APPLY_HISTORY
        if history.exists():
            for path in history.iterdir():
                record = json.loads(path.read_bytes())
                if (record['root'] != str(root) or path.name != record['id'] + '.json'
                        or record['state'] not in ('committed', 'rolled_back')):
                    raise ApplyRecoveryError('入账历史不属于此账本或仍未完成')
                states[record['id']] = record['state']
        epoch = root / APPLY_EPOCH
        if epoch.exists():
            record = json.loads(epoch.read_bytes())
            phase, attempt = record['phase'], record['apply_id']
            if phase not in ('committed', 'rolled_back') or (attempt is not None and states.get(attempt) != phase):
                raise ApplyRecoveryError('入账发布世代仍未完成或与历史不符')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ApplyRecoveryError('入账历史无法核实') from exc


class ApplyRecovery:
    def __init__(self, root, month, *, capability=None, checkpoint=None, publication_epoch=False):
        root = Path(root)
        if (not root.is_absolute() or '..' in root.parts or root != root.resolve()
                or not root.is_dir()):
            raise ApplyRecoveryError('root must be canonical absolute physical root')
        if not isinstance(month, str) or not re.fullmatch(r'(?!0000)[0-9]{4}-(0[1-9]|1[0-2])', month):
            raise ApplyRecoveryError('invalid month')
        self.root, self.month = root, month
        self.capability = capability if capability is not None else DarwinCapability()
        self.protocol = getattr(self.capability, 'protocol', DARWIN_PROTOCOL)
        self.checkpoint = checkpoint if checkpoint is not None else lambda event: None
        year, mm = month.split('-')
        self.targets = (f'ledger/{year}/{mm}.bean', 'main.bean', 'accounts.bean',
                        'config/rules.yaml', 'config/durables.yaml', f'review/{month}.yaml',
                        'config/accounts-registry.yaml')
        self.pending = root / 'ledger' / (APPLY_PENDING_PREFIX + month)
        self.history = root / APPLY_HISTORY
        self.epoch_path = root / APPLY_EPOCH if publication_epoch else None
        self._chain(root)

    def _chain(self, path):
        if not path.is_relative_to(self.root):
            raise ApplyRecoveryError('path escapes root')
        current = self.root
        for part in ('.', *path.relative_to(self.root).parts):
            current = current / part
            try:
                st = current.lstat()
            except FileNotFoundError:
                continue
            is_reparse = self.protocol != DARWIN_PROTOCOL and self.capability.is_link(st)
            if stat.S_ISLNK(st.st_mode) or is_reparse:
                raise ApplyRecoveryError(f'symbolic path: {current}')
            if current != path and not stat.S_ISDIR(st.st_mode):
                raise ApplyRecoveryError(f'non-directory path: {current}')

    def _mkdir(self, directory):
        self._chain(directory)
        if not directory.exists():
            self._mkdir(directory.parent)
            self.capability.mkdir(directory)

    def _path(self, relative):
        if relative not in self.targets:
            raise ApplyRecoveryError('not an apply target')
        path = self.root / relative
        self._chain(path)
        if not path.parent.is_dir():
            raise ApplyRecoveryError('missing target parent')
        return path

    def _target(self, path):
        path = Path(path)
        if not path.is_absolute() or '..' in path.parts:
            raise ApplyRecoveryError('writer requires exact absolute target')
        try:
            relative = path.relative_to(self.root).as_posix()
        except ValueError as exc:
            raise ApplyRecoveryError('not an apply target') from exc
        self._path(relative)
        return relative

    def _save(self, record):
        path = self.history / (record['id'] + '.json')
        self._chain(path)
        self.capability.write_control(path, json.dumps(record, sort_keys=True).encode())

    def _advance_epoch(self, apply_id, phase, *, durable=True):
        if self.epoch_path is not None:
            self._chain(self.epoch_path)
            generation = dict(apply_id=apply_id, phase=phase, epoch=uuid.uuid4().hex)
            data = json.dumps(generation, sort_keys=True).encode()
            if durable:
                self.capability.write_control(self.epoch_path, data)
            else:
                replace_bytes(self.epoch_path, data, mode_policy='legacy-temp', sync_directory=False)

    def check_legacy_marker(self):
        """An older platform may handle only absence or an exact legacy marker."""
        self._chain(self.pending)
        try:
            raw = self.pending.read_bytes()
        except FileNotFoundError:
            return
        if raw not in LEGACY_MARKERS:
            raise ApplyRecoveryError('pending apply format is not supported by the legacy writer')

    def legacy_epoch(self, phase):
        self._advance_epoch(None, phase, durable=False)

    def _load(self):
        self._chain(self.pending)
        try:
            raw = self.pending.read_bytes()
        except FileNotFoundError:
            return None
        if raw in LEGACY_MARKERS:
            raise LegacyApplyPending('legacy apply pending; preserve and rebuild explicitly')
        if not raw.startswith(b'{'):
            raise ApplyRecoveryError('unknown apply marker; preserved')
        try:
            marker = json.loads(raw)
            if set(marker) != {'protocol', 'id'} or marker['protocol'] != self.protocol:
                raise ValueError('unknown marker')
            apply_id = marker['id']
            if not isinstance(apply_id, str) or not re.fullmatch('[0-9a-f]{32}', apply_id):
                raise ValueError('bad ID')
            path = self.history / (apply_id + '.json')
            self._chain(path)
            record = json.loads(path.read_bytes())
            self._validate(record, apply_id)
            self._check_marker(record)
            return record
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise ApplyRecoveryError(f'invalid apply journal: {exc}') from exc

    def _matches(self, a, b, *, times=False):
        return _equal(a, b, times=times, metadata_fields=self.capability.metadata_fields)

    def _validate_value(self, value):
        if value is None:
            return
        fields = {'data', 'sha256', 'state_sha256', 'size'} | self.capability.metadata_fields
        if not isinstance(value, dict) or set(value) != fields:
            raise ValueError('invalid payload fields')
        if value['state_sha256'] != _state_hash(value):
            raise ValueError('full payload/metadata checksum mismatch')
        data = _bytes(value)
        if (type(value['size']) is not int or len(data) != value['size']
                or hashlib.sha256(data).hexdigest() != value['sha256']):
            raise ValueError('payload hash/size mismatch')
        if type(value['mtime_ns']) is not int or value['mtime_ns'] < 0:
            raise ValueError('invalid metadata integer')
        self.capability.validate_metadata(value)

    def _validate(self, r, apply_id):
        binding = self.capability.binding(self.root)
        fields = {'protocol', 'id', 'root', 'month', 'state', 'before', 'ops', 'facts'} | binding.keys()
        if (not isinstance(r, dict)
                or set(r) not in (fields, fields | {'legacy', 'before_is_rebuild_start'})
                or not isinstance(r['before'], dict) or not isinstance(r['ops'], list)):
            raise ValueError('invalid journal structure')
        if (r['protocol'] != self.protocol or r['id'] != apply_id
                or r['root'] != str(self.root) or any(r[key] != value for key, value in binding.items())
                or r['month'] != self.month
                or r['state'] not in ('prepared', 'active', 'recovering', 'rolled_back', 'committed')
                or set(r['before']) != set(self.targets)):
            raise ValueError('journal identity/state/targets mismatch')
        if not isinstance(r['facts'], list) or any(
                not isinstance(p, list) or len(p) != 2 or any(type(x) is not str for x in p)
                for p in r['facts']):
            raise ValueError('invalid diagnostic facts')
        if 'legacy' in r:
            legacy = r['legacy']
            if (r['before_is_rebuild_start'] is not True or not isinstance(legacy, dict)
                    or set(legacy) != {'marker', 'pointer'}
                    or legacy['marker'] is None or legacy['pointer'] is None):
                raise ValueError('invalid legacy preservation')
            for value in legacy.values():
                self._validate_value(value)
            if _bytes(legacy['marker']) not in LEGACY_MARKERS:
                raise ValueError('unknown preserved legacy marker')
            expected = json.dumps(dict(protocol=r['protocol'], id=r['id'])).encode()
            if _bytes(legacy['pointer']) != expected:
                raise ValueError('legacy pointer identity mismatch')
        previous = {p: 0 for p in self.targets}
        for value in r['before'].values():
            self._validate_value(value)
        for seq, op in enumerate(r['ops'], 1):
            if not isinstance(op, dict):
                raise ValueError('invalid op structure')
            if (type(op['seq']) is not int or op['seq'] != seq or op['path'] not in previous
                    or type(op['previous']) is not int or op['previous'] != previous[op['path']]
                    or type(op['applied']) is not bool):
                raise ValueError('invalid op chain')
            previous[op['path']] = seq
            self._validate_value(op['after'])

    def status(self):
        try:
            r = self._load()
        except LegacyApplyPending:
            # A plain marker carries no attempt identity, even if history has
            # byte-identical rebuild starts. Retained history is not authority.
            return ApplyStatus('legacy_pending')
        return ApplyStatus('idle') if r is None else ApplyStatus(
            r['state'], r['id'], tuple(tuple(p) for p in r['facts']))

    def begin(self, facts=()):
        return self._begin(facts, legacy=False)

    def begin_legacy_rebuild(self, facts=()):
        """Explicit apply only, after caller lock/fresh/input validation.

        Captures the rebuild START, not the interrupted legacy transaction's
        unknowable original before. Does not parse, repair or learn business data.
        """
        return self._begin(facts, legacy=True)

    def _begin(self, facts, *, legacy):
        if type(facts) is not tuple or any(type(p) is not tuple or len(p) != 2
                or any(type(x) is not str for x in p) for p in facts):
            raise TypeError('facts must be immutable string pairs, not authorization')
        self.capability.require()
        binding = self.capability.binding(self.root)
        marker = None
        if legacy:
            self._chain(self.pending)
            marker = self.capability.capture(self.pending)
            if marker is None or _bytes(marker) not in LEGACY_MARKERS:
                raise ApplyRecoveryError('exact legacy marker required; preserved')
        elif self._load() is not None:
            raise ApplyPending('explicit recover and fresh input validation required')
        for relative in self.targets:
            self._mkdir((self.root / relative).parent)
        self._mkdir(self.history)
        before = {p: self.capability.capture(self._path(p)) for p in self.targets}
        # All seven capabilities, including creator-selected group and inherited ACL,
        # are checked before pending or any output publication.
        for p, value in before.items():
            with self.capability.stage(self._path(p), value):
                pass
        r = dict(protocol=self.protocol, id=uuid.uuid4().hex, root=str(self.root),
                 month=self.month, state='prepared', before=before, ops=[], facts=[list(p) for p in facts],
                 **binding)
        history_path = self.history / (r['id'] + '.json')
        self._chain(history_path)
        # Caller holds the root lock. A fresh attempt must never replace retained
        # evidence, including a damaged/orphan record with the same random ID.
        if history_path.exists():
            raise ApplyRecoveryError('apply ID already has retained history')
        pointer = json.dumps(dict(protocol=r['protocol'], id=r['id'])).encode()
        if legacy:
            marker_value = self.capability.make_value(self.pending, pointer, marker)
            r.update(before_is_rebuild_start=True, legacy=dict(marker=marker, pointer=marker_value))
            for value in r['legacy'].values():
                with self.capability.stage(self.pending, value):
                    pass
        self._validate(r, r['id'])
        self.checkpoint('before-prepared')
        self._save(r)
        self.checkpoint('prepared')
        if legacy:
            if not self._matches(self.capability.capture(self.pending), marker, times=True):
                raise ApplyRecoveryError('legacy marker changed before pointer replacement')
            self.checkpoint('before-pointer')
            self._publish_marker(r['legacy']['pointer'])
            self.checkpoint('after-pointer')
        else:
            self.capability.write_control(self.pending, pointer)
        self.checkpoint('begin')
        self._advance_epoch(r['id'], 'publishing')
        r['state'] = 'active'
        self._save(r)
        return ApplyTransaction(self, r)

    @contextmanager
    def transaction(self, facts=(), *, legacy=False):
        writer = self.begin_legacy_rebuild(facts) if legacy else self.begin(facts)
        try:
            yield writer
        except BaseException:
            self.recover()
            raise
        else:
            writer.commit()

    def _states(self, r):
        states = {p: [v] for p, v in r['before'].items()}
        for op in r['ops']:
            states[op['path']].append(op['after'])
        return states

    def _preflight(self, r, *, final=False):
        states = self._states(r)
        current = {}
        for p, values in states.items():
            path = self._path(p)
            now = self.capability.capture(path)
            accepted = [values[-1]] if final else values
            if not any(self._matches(now, value, times=final) for value in accepted):
                raise ApplyRecoveryError(f'third content/permissions: {p}')
            current[p] = now
        # Validate EVERY payload/capability before first recovery target write.
        for p, values in states.items():
            for value in values:
                with self.capability.stage(self._path(p), value):
                    pass
        return current

    def _publish(self, p, value):
        path = self._path(p)
        published, stage = False, 'stage'
        try:
            if value is None:
                stage, published = 'unlink', None
                self.capability.remove(path, missing_ok=True)
                published = True
            else:
                with self.capability.stage(path, value) as (temporary, _):
                    stage, published = 'replace', None
                    self.capability.replace_staged(temporary, path)
                    published = True
            stage = 'directory-sync'
            self.capability.sync_namespace(path.parent)
        except AtomicReplaceError:
            raise
        except OSError as exc:
            raise AtomicReplaceError(path, stage, published, exc) from exc

    def _publish_marker(self, value):
        """Same-directory atomic marker replacement, including exact metadata."""
        published, stage = False, 'marker-stage'
        try:
            with self.capability.stage(self.pending, value) as (temporary, _):
                published, stage = None, 'marker-replace'
                self.capability.replace_staged(temporary, self.pending)
                published, stage = True, 'marker-directory-sync'
                self.checkpoint('marker-replaced')
                self.capability.sync_namespace(self.pending.parent)
        except AtomicReplaceError:
            raise
        except OSError as exc:
            raise AtomicReplaceError(self.pending, stage, published, exc) from exc

    def _check_marker(self, r):
        if 'legacy' not in r:
            return
        now = self.capability.capture(self.pending)
        values = [r['legacy']['pointer']]
        if r['state'] == 'rolled_back':
            values.append(r['legacy']['marker'])
        if not any(self._matches(now, value, times=True) for value in values):
            raise ApplyRecoveryError('legacy marker content/permissions/mtime changed')

    def _finish(self, r):
        self.checkpoint(r['state'])
        self._check_marker(r)
        self._advance_epoch(r['id'], r['state'])
        try:
            if 'legacy' in r and r['state'] == 'rolled_back':
                if not self._matches(self.capability.capture(self.pending), r['legacy']['marker'], times=True):
                    self._publish_marker(r['legacy']['marker'])
                self.checkpoint('legacy-restored')
                return ApplyStatus(r['state'], r['id'], tuple(tuple(p) for p in r['facts']))
            self.capability.remove(self.pending, missing_ok=False)
            self.capability.sync_namespace(self.pending.parent)
        except AtomicReplaceError:
            raise  # retain marker publication's precise stage/unknown result
        except OSError as exc:
            raise AtomicReplaceError(self.pending, 'pending-cleanup', True, exc) from exc
        return ApplyStatus(r['state'], r['id'], tuple(tuple(p) for p in r['facts']))

    def recover(self):
        self.capability.require()
        try:
            r = self._load()
        except LegacyApplyPending:
            return ApplyStatus('legacy_pending')
        if r is None:
            return ApplyStatus('idle')
        self._check_marker(r)
        if r['state'] == 'committed':
            self._preflight(r, final=True)
            return self._finish(r)
        if r['state'] == 'rolled_back' and 'legacy' in r:
            # Only the explicit pointer identifies this rolled-back attempt.
            # Require exact start metadata as well; never overwrite later edits.
            for p, value in r['before'].items():
                if not self._matches(self.capability.capture(self._path(p)), value, times=True):
                    raise ApplyRecoveryError('legacy rollback receipt differs from current start')
            return self._finish(r)
        self._preflight(r)
        self._advance_epoch(r['id'], 'recovering')
        r['state'] = 'recovering'
        self._save(r)
        for index, (p, before) in enumerate(r['before'].items()):
            # Recheck cooperative state directly before replacement as well.
            now = self.capability.capture(self._path(p))
            if not any(self._matches(now, v) for v in self._states(r)[p]):
                raise ApplyRecoveryError(f'target changed after preflight: {p}')
            if not self._matches(now, before, times=True):
                self._publish(p, before)
            self.checkpoint(f'rollback:{index + 1}')
        for p, value in r['before'].items():
            if not self._matches(self.capability.capture(self._path(p)), value, times=True):
                raise ApplyRecoveryError('before verification failed')
        r['state'] = 'rolled_back'
        self._save(r)
        return self._finish(r)


class ApplyTransaction:
    def __init__(self, adapter, record):
        self.adapter, self.record = adapter, record
        self.closed = False
        self.failed = False

    @property
    def apply_id(self):
        return self.record['id']

    def _check(self):
        if self.closed or self.failed:
            raise ApplyRecoveryError('transaction closed/failed; explicit recovery required')
        live = self.adapter._load()
        if live != self.record or live['state'] != 'active':
            raise ApplyRecoveryError('transaction no longer active')

    def _write(self, path, data=None, mtime=None, remove=False):
        self._check()
        a, r = self.adapter, self.record
        p = a._target(path)
        current = a.capability.capture(a._path(p))
        expected = a._states(r)[p][-1]
        if not a._matches(current, expected, times=True):
            raise ApplyRecoveryError('target changed before write')
        if remove:
            after = None
        else:
            after = a.capability.make_value(a._path(p), data, r['before'][p], mtime)
        # A structurally valid after may not be physically representable (e.g.
        # an out-of-range mtime). Never poison the durable chain with it: recovery
        # must still be able to validate ALL registered states, not ignore one.
        a._validate_value(after)
        with a.capability.stage(a._path(p), after):
            pass
        op = dict(seq=len(r['ops']) + 1, path=p,
                  previous=max((o['seq'] for o in r['ops'] if o['path'] == p), default=0),
                  after=after, applied=False, outcome='registered')
        r['ops'].append(op)
        try:
            a._save(r)  # durable registration BEFORE publication
            a.checkpoint('registered')
            a._publish(p, after)
            a.checkpoint('published')
            op['applied'] = True
            op['outcome'] = 'applied'
            a._save(r)
        except BaseException as exc:
            self.failed = True
            op['outcome'] = 'failed-or-unknown'
            op['error'] = dict(type=type(exc).__name__, message=str(exc),
                               stage=getattr(exc, 'stage', 'registration-or-diagnostic'),
                               published=getattr(exc, 'published', None))
            try:
                a._save(r)
            except BaseException as diagnostic_error:
                exc.add_note(f'failure diagnostic could not be persisted: {diagnostic_error}')
            raise

    def replace(self, path, data: bytes):
        if not isinstance(data, bytes):
            raise TypeError('replace requires bytes')
        self._write(path, data=data)

    def remove(self, path):
        self._write(path, remove=True)

    def set_mtime(self, path, mtime_ns: int):
        if type(mtime_ns) is not int or mtime_ns < 0:
            raise ValueError('mtime_ns must be a nonnegative integer')
        self._check()
        p = self.adapter._target(path)
        value = self.adapter.capability.capture(self.adapter._path(p))
        if value is None:
            raise ApplyRecoveryError('mtime requires existing file')
        self._write(path, data=_bytes(value), mtime=mtime_ns)

    def commit(self):
        self._check()
        a, r = self.adapter, self.record
        try:
            a._preflight(r, final=True)
            r['state'] = 'committed'
            a._save(r)
            self.closed = True
            return a._finish(r)
        except BaseException:
            self.failed = True
            raise
