"""Optional device-only channel artwork, independent of financial records."""
import base64
import binascii
import json
from pathlib import Path
import re
import struct
from threading import Lock
import zlib

from core.adapters.json_files import atomic_json


_MAX_PACK = 2 * 1024 * 1024
_PREFIX = 'data:image/png;base64,'


def _png(value):
    if not isinstance(value, str) or not value.startswith(_PREFIX) or len(value) > len(_PREFIX) + 131072:
        return False
    data = base64.b64decode(value[len(_PREFIX):], validate=True)
    if not data.startswith(b'\x89PNG\r\n\x1a\n') or len(data) < 57:
        return False
    pos = 8
    pixels = False
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from('>I4s', data, pos)
        end = pos + size + 8
        if end + 4 > len(data) or struct.unpack_from('>I', data, end)[0] != zlib.crc32(data[pos+4:end]):
            return False
        if pos == 8:
            if kind != b'IHDR' or size != 13:
                return False
            width, height = struct.unpack_from('>II', data, pos+8)
            if width != height or not 16 <= width <= 512:
                return False
        elif kind in {b'IHDR', b'acTL', b'fcTL', b'fdAT'}:
            return False
        elif kind == b'IDAT':
            pixels = True
        elif kind == b'IEND':
            return pixels and size == 0 and end + 4 == len(data)
        pos = end + 4
    return False


def _valid(pack):
    if not isinstance(pack, dict) or set(pack) != {'version', 'icons'} or type(pack['version']) is not int or pack['version'] != 1:
        return False
    icons = pack['icons']
    return (isinstance(icons, dict) and 1 <= len(icons) <= 256
            and all(isinstance(k, str) and re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,95}', k)
                    and _png(v) for k, v in icons.items())
            and len(json.dumps(pack, indent=2)) < _MAX_PACK)


class DeviceIcons:
    def __init__(self, home):
        self._path = Path(home) / 'desktop-icons.json'
        self._lock = Lock()

    def call(self, action, value=None):
        with self._lock:
            try:
                if self._path.is_symlink():
                    return None
                if action == 'remove':
                    self._path.unlink(missing_ok=True)
                    return {}
                if action == 'install':
                    if not _valid(value):
                        return None
                    atomic_json(self._path, value)
                    return value['icons']
                if action != 'read':
                    return None
                if not self._path.exists():
                    return {}
                if not self._path.is_file() or self._path.stat().st_size > _MAX_PACK:
                    return None
                pack = json.loads(self._path.read_bytes())
                return pack['icons'] if _valid(pack) else None
            except (OSError, ValueError, binascii.Error, RecursionError):
                return None
