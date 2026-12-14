"""Read the code bundle's source catalogue using the existing modification cache."""
from pathlib import Path

import yaml


_PATH = Path(__file__).parents[2] / "config" / "channels.yaml"
_cache = {}


def _read_channel_file(path=None):
    path = Path(path) if path else _PATH
    key = str(path)
    mtime = path.stat().st_mtime_ns
    hit = _cache.get(key)
    if hit is None or hit[0] != mtime:
        _cache[key] = (mtime, yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return _cache[key][1]



def read_channel_definitions():
    """Read only the bundled catalogue at this application's code location."""
    from core.adapters.community_catalog import local_provider, providers
    document = _read_channel_file()
    return {**document, 'channels': [*(document.get('channels') or []), *providers(), local_provider()]}
