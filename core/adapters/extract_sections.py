"""Read the durable beangulp section header without loading matching or ledger code."""
import re
from pathlib import Path

from core.contracts.month_files import EXTRACT_TRAILER_HEAD

_SECTION = re.compile(r"^\*+[ \t]+(\S.*?)[ \t]*$")
_LEGACY_POSTING_SECTION = re.compile(r"^\*+\s+(.+?)\s*$")

_INPUTS_RE = re.compile(r"^;; extract-inputs: v1 ([0-9a-f]{16})\s*$", re.M)

_INPUT_LINE_RE = re.compile(r"^;;   (.+?)  ([0-9a-f]{64})\s*$", re.M)

_EXTRACT_D_RE = re.compile(r"^;; extract-digest: v1 ([0-9a-f]{16})\s*$", re.M)


def extracted_sources(path, *, legacy_posting_names=False):
    """Return (source line, original basename) pairs for the extraction."""
    text = Path(path).read_text(encoding="utf-8")
    result = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if legacy_posting_names:
            match = _LEGACY_POSTING_SECTION.match(line)
            if match:
                result.append((lineno, Path(match[1]).name))
        else:
            match = _SECTION.match(line)
            if match:
                raw = match[1].replace("\\", "/").rstrip("/")
                result.append((lineno, raw.rsplit("/", 1)[-1]))
    return result


def read_extract_trailer(path):
    """`{inputs: {文件名: sha256}, inputs_digest, extract}`；没有快照
    （纪元前的提取产物、手拼的产物）返回 None。"""
    from core import read_context

    try:
        text = read_context.file_text(path)
    except (FileNotFoundError,NotADirectoryError):
        return None
    except OSError as exc:
        if exc.filename is not None:
            exc.filename = str(Path(path))
        raise
    i = text.rfind(EXTRACT_TRAILER_HEAD)
    if i < 0:
        return None
    tail = text[i:]
    m = re.search(_INPUTS_RE, tail)
    if not m:
        return None
    e = re.search(_EXTRACT_D_RE, tail)
    return {"inputs": {k: v for k, v in re.findall(_INPUT_LINE_RE, tail)},
            "inputs_digest": m.group(1),
            "extract": e.group(1) if e else None}
