"""Opt-in local NTFS storage for ordinary apply process-exit recovery.

The production selector stays on the existing Windows path. This candidate
requires existing access to the complete file security descriptor. It never
enables privileges or guesses an unreadable SACL. Unsupported NTFS streams,
attributes, and path aliases are refused before output publication.
"""
from contextlib import ExitStack, closing, contextmanager
import ctypes as C
from ctypes import wintypes as W
import errno
from functools import cached_property
import os
import stat
import struct
import time
import uuid

from core.adapters.apply_recovery import ApplyCapabilityError, ApplyRecoveryError, _bytes, _payload
from core.adapters.storage_atomic import AtomicReplaceError


PROTOCOL = 'apply-before-v2-ntfs'
_ATTRIBUTES = (0x20, 0x80)  # ARCHIVE or NORMAL, no other flags
_REPARSE_POINT = 0x400
_METADATA = frozenset({'attributes', 'security', 'control', 'mtime_ns'})
_SECURITY_INFO = 0x0f  # OWNER, GROUP, DACL, SACL
_OWNER_ONLY = 'D:P(A;;FA;;;OW)'  # Protected DACL granting the file's owner full access.
_INVALID_HANDLE = C.c_void_p(-1).value
_STREAM = struct.Struct('<IIqI')  # WIN32_STREAM_ID through dwStreamNameSize


class _SecurityAttributes(C.Structure):
    _fields_ = [('length', W.DWORD), ('descriptor', C.c_void_p), ('inherit', W.BOOL)]


class _FileIdInfo(C.Structure):
    _fields_ = [('volume', C.c_uint64), ('file_id', C.c_ubyte * 16)]


class _FileBasicInfo(C.Structure):
    _fields_ = [('creation', C.c_int64), ('access', C.c_int64), ('write', C.c_int64),
                ('change', C.c_int64), ('attributes', W.DWORD)]


def _native_path(path):
    value = str(path)
    if value.startswith('\\\\?\\'):
        return value
    if value.startswith('\\\\'):
        raise ApplyCapabilityError('Windows apply requires a local NTFS drive')
    return '\\\\?\\' + value


def _primary_stream(chunks, expected_size):
    # BackupRead reports every serialized stream. Accept only the unnamed
    # data stream (or no stream for an empty file), never silently drop EAs,
    # alternate streams, object identifiers, sparse blocks, or links.
    header = bytearray()
    content = bytearray()
    seen = False
    for chunk in chunks:
        if not seen:
            take = min(len(chunk), _STREAM.size - len(header))
            header.extend(chunk[:take])
            chunk = chunk[take:]
            if len(header) < _STREAM.size:
                continue
            kind, attributes, size, name_size = _STREAM.unpack(header)
            if (kind, attributes, size, name_size) != (1, 0, expected_size, 0):
                raise ApplyCapabilityError('unsupported NTFS backup stream')
            seen = True
        content.extend(chunk)
        if len(content) > expected_size:
            raise ApplyCapabilityError('additional NTFS backup streams are unsupported')
    if len(content) != expected_size or (header and not seen):
        raise ApplyRecoveryError('incomplete NTFS backup stream')
    return bytes(content)


class _Win32:
    """Documented ABI. Calls are issued only when this candidate is selected."""

    def __init__(self):
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        self.security = C.WinDLL('advapi32', use_last_error=True)
        pointer = C.c_void_p
        dwordp = C.POINTER(W.DWORD)
        ptrp = C.POINTER(pointer)
        for library, signatures in (
            (self.kernel, {
                'CreateFileW': (W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, pointer, W.DWORD, W.DWORD, W.HANDLE),
                'CreateDirectoryW': (W.BOOL, W.LPCWSTR, pointer),
                'CloseHandle': (W.BOOL, W.HANDLE),
                'LocalFree': (pointer, pointer),
                'GetVolumePathNameW': (W.BOOL, W.LPCWSTR, W.LPWSTR, W.DWORD),
                'GetDriveTypeW': (W.UINT, W.LPCWSTR),
                'GetVolumeInformationByHandleW': (W.BOOL, W.HANDLE, W.LPWSTR, W.DWORD,
                                                  dwordp, dwordp, dwordp, W.LPWSTR, W.DWORD),
                'GetFileInformationByHandleEx': (W.BOOL, W.HANDLE, W.INT, pointer, W.DWORD),
                'BackupRead': (W.BOOL, W.HANDLE, pointer, W.DWORD, dwordp, W.BOOL, W.BOOL, ptrp),
                'WriteFile': (W.BOOL, W.HANDLE, pointer, W.DWORD, dwordp, pointer),
                'FlushFileBuffers': (W.BOOL, W.HANDLE),
                'SetFileInformationByHandle': (W.BOOL, W.HANDLE, W.INT, pointer, W.DWORD),
                'MoveFileExW': (W.BOOL, W.LPCWSTR, W.LPCWSTR, W.DWORD),
            }),
            (self.security, {
                'GetSecurityInfo': (W.DWORD, W.HANDLE, W.INT, W.DWORD,
                                    ptrp, ptrp, ptrp, ptrp, ptrp),
                'GetSecurityDescriptorControl': (W.BOOL, pointer, C.POINTER(W.WORD), dwordp),
                'ConvertSecurityDescriptorToStringSecurityDescriptorW':
                    (W.BOOL, pointer, W.DWORD, W.DWORD, ptrp, dwordp),
                'ConvertStringSecurityDescriptorToSecurityDescriptorW':
                    (W.BOOL, W.LPCWSTR, W.DWORD, ptrp, dwordp),
            }),
        ):
            for name, (result, *args) in signatures.items():
                function = getattr(library, name)
                function.restype, function.argtypes = result, args

    @staticmethod
    def stat(path):
        return path.lstat()

    @staticmethod
    def checked(value):
        if not value:
            raise C.WinError(C.get_last_error())
        return value

    @contextmanager
    def open(self, path, access, share, flags, *, creation=3, attributes=None):
        handle = self.kernel.CreateFileW(_native_path(path), access, share, attributes, creation, flags, None)
        if handle == _INVALID_HANDLE:
            raise C.WinError(C.get_last_error())
        try:
            yield handle
        finally:
            self.checked(self.kernel.CloseHandle(handle))

    @contextmanager
    def descriptor(self, sddl):
        native = C.c_void_p()
        self.checked(self.security.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, C.byref(native), None))
        try:
            yield _SecurityAttributes(C.sizeof(_SecurityAttributes), native.value, False)
        finally:
            self.kernel.LocalFree(native)

    def security_of(self, handle):
        native, rendered = C.c_void_p(), C.c_void_p()
        code = self.security.GetSecurityInfo(handle, 1, _SECURITY_INFO, None, None, None, None, C.byref(native))
        if code:
            raise C.WinError(code)
        try:
            control, revision = W.WORD(), W.DWORD()
            self.checked(self.security.GetSecurityDescriptorControl(native, C.byref(control), C.byref(revision)))
            self.checked(self.security.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                native, revision.value, _SECURITY_INFO, C.byref(rendered), None))
            return C.wstring_at(rendered), control.value
        finally:
            self.kernel.LocalFree(rendered)
            self.kernel.LocalFree(native)

    def root_id(self, root):
        volume = C.create_unicode_buffer(32768)
        self.checked(self.kernel.GetVolumePathNameW(_native_path(root), volume, len(volume)))
        if self.kernel.GetDriveTypeW(volume.value) != 3:  # DRIVE_FIXED
            raise ApplyCapabilityError('Windows apply requires a fixed local drive')
        # FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT.
        with self.open(root, 0x01020080, 7, 0x02200000) as handle:
            # Prove complete security read access before creating a journal,
            # directory, marker or temp file. No token privileges are enabled.
            self.security_of(handle)
            file_system = C.create_unicode_buffer(256)
            self.checked(self.kernel.GetVolumeInformationByHandleW(handle, None, 0, None, None, None,
                                                                    file_system, len(file_system)))
            if file_system.value != 'NTFS':
                raise ApplyCapabilityError('Windows apply requires NTFS')
            identity = _FileIdInfo()
            self.checked(self.kernel.GetFileInformationByHandleEx(handle, 18, C.byref(identity), C.sizeof(identity)))
        return f'{identity.volume:016x}:{bytes(identity.file_id).hex()}'

    def backup_chunks(self, handle):
        context = C.c_void_p()
        buffer = C.create_string_buffer(1 << 16)
        count = W.DWORD()
        try:
            while True:
                self.checked(self.kernel.BackupRead(handle, buffer, len(buffer), C.byref(count),
                                                    False, False, C.byref(context)))
                if not count.value:
                    return
                yield buffer.raw[:count.value]
        finally:
            self.checked(self.kernel.BackupRead(handle, None, 0, C.byref(count),
                                                True, False, C.byref(context)))

    def read(self, path, size):
        # GENERIC_READ + READ_CONTROL + ACCESS_SYSTEM_SECURITY. Deny write and
        # delete sharing while bytes and security are sampled from one handle.
        with self.open(path, 0x81020000, 1, 0x00200000) as handle:
            security, control = self.security_of(handle)
            with closing(self.backup_chunks(handle)) as chunks:
                data = _primary_stream(chunks, size)
            return data, security, control

    def mkdir(self, path):
        with self.descriptor(_OWNER_ONLY) as descriptor:
            self.checked(self.kernel.CreateDirectoryW(_native_path(path), C.byref(descriptor)))

    @contextmanager
    def stage_file(self, path, data, security, attributes, mtime_ns):
        created = False
        try:
            with self.descriptor(security) as descriptor:
                # Descriptor installed at CREATE_NEW, before any financial byte.
                with self.open(path, 0x40000000, 0, 0x80000080, creation=1,
                               attributes=C.byref(descriptor)) as handle:
                    created = True
                    for start in range(0, len(data), 1 << 20):
                        body = data[start:start + (1 << 20)]
                        count = W.DWORD()
                        self.checked(self.kernel.WriteFile(handle, body, len(body), C.byref(count), None))
                        if count.value != len(body):
                            raise OSError('short Windows apply write')
                    filetime = mtime_ns // 100 + 116444736000000000
                    info = _FileBasicInfo(0, 0, filetime, 0, attributes)
                    self.checked(self.kernel.SetFileInformationByHandle(handle, 0, C.byref(info), C.sizeof(info)))
                    self.checked(self.kernel.FlushFileBuffers(handle))
            yield
        finally:
            if created:
                path.unlink(missing_ok=True)

    def move(self, temporary, target):
        # Same directory; never allow a copy across volumes.
        self.checked(self.kernel.MoveFileExW(_native_path(temporary), _native_path(target), 0x9))


class WindowsApplyStorage:
    """Versioned metadata + synchronous namespace operations for the W6 protocol."""

    protocol = PROTOCOL
    metadata_fields = _METADATA

    @cached_property
    def _api(self):
        if os.name != 'nt':
            raise ApplyCapabilityError('Windows apply candidate requires Windows')
        return _Win32()

    def require(self):
        # Merely constructing the adapter never touches a root.
        _ = self._api

    def binding(self, root):
        try:
            return {'windows_root_id': self._api.root_id(root)}
        except OSError as exc:
            raise ApplyCapabilityError('cannot verify supported NTFS root') from exc

    @staticmethod
    def is_link(info):
        return bool(getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT)

    @staticmethod
    def _validate_security(security, control):
        if (not isinstance(security, str) or not security or '\x00' in security
                or len(security) > 65535 or not all(token in security for token in ('O:', 'G:', 'D:'))
                or 'NO_ACCESS_CONTROL' in security or type(control) is not int or not 0 <= control <= 0xffff):
            raise ValueError('unverifiable Windows security descriptor')

    def validate_metadata(self, value):
        self._validate_security(value['security'], value['control'])
        if (type(value['attributes']) is not int or value['attributes'] not in _ATTRIBUTES
                or value['mtime_ns'] % 100 or value['mtime_ns'] // 100 + 116444736000000000 >= 1 << 63):
            raise ValueError('unrepresentable NTFS file attributes or timestamp')

    def capture(self, path):
        try:
            before = self._api.stat(path)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(before.st_mode) or self.is_link(before) or before.st_nlink != 1:
            raise ApplyCapabilityError('unsupported NTFS file identity')
        if before.st_file_attributes not in _ATTRIBUTES:
            raise ApplyCapabilityError('special NTFS attributes are unsupported')
        try:
            content, security, control = self._api.read(path, before.st_size)
        except OSError as exc:
            raise ApplyCapabilityError('cannot read complete security descriptor and streams') from exc
        after = self._api.stat(path)
        fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_nlink', 'st_file_attributes')
        if any(getattr(before, key) != getattr(after, key) for key in fields):
            raise ApplyRecoveryError('NTFS target changed during capture')
        value = _payload(content, dict(attributes=before.st_file_attributes, security=security,
                                       control=control, mtime_ns=before.st_mtime_ns))
        try:
            self.validate_metadata(value)
        except ValueError as exc:
            raise ApplyCapabilityError('cannot preserve NTFS metadata') from exc
        return value

    @contextmanager
    def stage(self, path, value):
        temporary = path.parent / ('.apply-ntfs-' + uuid.uuid4().hex)
        body = _bytes(value) if value else b''
        security = value['security'] if value else _OWNER_ONLY
        attributes = value['attributes'] if value else 0x20
        modified = value['mtime_ns'] if value else (time.time_ns() // 100) * 100
        with ExitStack() as cleanup:
            try:
                cleanup.enter_context(self._api.stage_file(temporary, body, security, attributes, modified))
            except OSError as exc:
                raise ApplyCapabilityError('cannot stage original NTFS security metadata') from exc
            observed = self.capture(temporary)
            if observed is None or (value is not None and value != observed):
                raise ApplyCapabilityError('staged NTFS security metadata or bytes could not be verified')
            yield temporary, observed

    def make_value(self, path, data, origin, mtime_ns=None):
        if origin is None:
            with self.stage(path, None) as (_, origin):
                pass
        info = {key: origin[key] for key in _METADATA}
        info['mtime_ns'] = (time.time_ns() // 100) * 100 if mtime_ns is None else mtime_ns
        return _payload(data, info)

    def mkdir(self, path):
        self._api.mkdir(path)

    def replace_staged(self, temporary, path):
        if temporary.parent != path.parent:
            raise ApplyCapabilityError('NTFS publication requires same-directory staging')
        expected = self.capture(temporary)
        if expected is None:
            raise ApplyCapabilityError('NTFS staging file is missing')
        try:
            self._api.move(temporary, path)
        except OSError as exc:
            raise AtomicReplaceError(path, 'ntfs-move', None, exc) from exc
        try:
            if self.capture(path) != expected:
                raise OSError(errno.EIO, 'NTFS publication read-back differs')
        except (OSError, ApplyRecoveryError) as exc:
            cause = exc if isinstance(exc, OSError) else OSError(errno.EIO, str(exc))
            raise AtomicReplaceError(path, 'ntfs-readback', True, cause) from exc

    @staticmethod
    def remove(path, *, missing_ok):
        path.unlink(missing_ok=missing_ok)

    @staticmethod
    def sync_namespace(directory):
        # Scope is abrupt process termination; no portable directory flush
        # promise. A synchronous rename is issued with MOVEFILE_WRITE_THROUGH.
        if not directory.is_dir():
            raise FileNotFoundError(directory)

    def write_control(self, path, data):
        before = self.capture(path)
        after = self.make_value(path, data, before)
        with self.stage(path, after) as (temporary, _):
            self.replace_staged(temporary, path)
