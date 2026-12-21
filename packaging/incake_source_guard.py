"""Offline privacy checks for a staged incake source release."""

import base64
import binascii
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import unicodedata
from urllib.parse import unquote


class GuardError(ValueError):
    """A release check failed. The message is a category without input data."""


_HIDDEN_FILES = frozenset({
    ".gitattributes",
    ".gitignore",
    ".github/workflows/build-macos.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/verify.yml",
    ".markdownlint.json",
    ".node-version",
    "web/.node-version",
    "incake_connectors/.gitattributes",
    "incake_connectors/.github/ISSUE_TEMPLATE/bug.yml",
    "incake_connectors/.github/ISSUE_TEMPLATE/config.yml",
    "incake_connectors/.github/ISSUE_TEMPLATE/format.yml",
    "incake_connectors/.github/pull_request_template.md",
    "incake_connectors/.github/workflows/verify.yml",
})
_HIDDEN_DIRECTORIES = frozenset(
    parent.as_posix()
    for path in _HIDDEN_FILES
    for parent in PurePosixPath(path).parents
    if ".github" in parent.parts
)
_DEVICE_NAME = re.compile(r"con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]", re.I)
_PRIVATE_COMPONENT = re.compile(
    r"(?:private|personal|real|user)[-_.](?:data|ledger|policy|rules|statements|overrides)"
    r"(?:$|[-_.])|(?:credentials?|secrets?|tokens?|keychain|id_(?:ed25519|rsa))(?:$|[-_.])",
    re.I,
)
_PRIVATE_NAMES = frozenset({
    "account-data", "acceptance", "backups", "bank-statements", "cache", "credentials",
    "ledger-data", "ledgers", "ledgeracceptance", "local-data", "personal", "private",
    "pycache", "raw-statements", "secrets", "statements", "user-data",
    "accounts.json", "ledger.json", "policy.yaml", "policy.yml", "rules.json", "rules.yaml",
    "rules.yml", "workspaces.json",
})
_PROGRAM_PATHS_WITH_PRIVATE_NAMES = frozenset({
    "core/adapters/credential_files.py",
    "core/application/credential_management.py",
    "core/composition/credential_operations.py",
    "core/contracts/credential_values.py",
    "core/credential_validation.py",
    "core/credentials.py",
    "core/secret_stream.py",
    "web/src/components/setup/Credentials.tsx",
})
_PRIVATE_SUFFIXES = frozenset({
    ".bean", ".beancount", ".db", ".journal", ".key", ".keychain", ".keychain-db",
    ".ledger", ".mbox", ".mt940", ".numbers", ".ofx", ".p12", ".pfx", ".qfx",
    ".qif", ".sqlite", ".sqlite3", ".sqlite-shm", ".sqlite-wal",
})
_BINARY_SUFFIXES = frozenset({
    ".7z", ".bin", ".bz2", ".dmg", ".docx", ".exe", ".gif", ".gz", ".ico", ".jpeg",
    ".jpg", ".pdf", ".png", ".so", ".tar", ".ttf", ".wasm", ".webp", ".woff", ".woff2",
    ".xlsx", ".xz", ".zip",
})
_PINNED_BINARY_SHA256 = {
    "scripts/webstatic/InterVariable.woff2":
        "693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3",
}
_PRIVATE_MARKER = re.compile(
    r"\b(?:DO[_-]NOT[_-](?:PUBLISH|DISTRIBUTE|RELEASE)"
    r"|(?:INCAKE|RELEASE)[_-](?:PRIVATE|SENSITIVE|SECRET|CREDENTIAL)[_-][\w-]+"
    r"|(?:PRIVATE|SENSITIVE|CREDENTIAL)[_-](?:(?:TEST|ONLY)[_-])?(?:CANARY|MARKER)(?:[_-][\w-]+)?)\b",
    re.I,
)
_LOCAL_PATH = re.compile(
    r"(?:\bfile:/+(?=[\w.])|(?<![\w:/])/(?:Users|home|Volumes|root|private/var/folders)/"
    r"|(?<![\w/])[a-z]:[\\/](?![\\/]|Windows(?:[\\/]System32|[\\/]Fonts[\\/]msyh(?:bd)?\.ttc)?(?=$|[\s\"']))"
    r"|(?<![\w\\])\\\\(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\\[a-z0-9_$][a-z0-9._$-]*"
    r"|[?.]\\(?:[a-z]:\\|UNC\\[a-z0-9]))"
    r"|(?<![\w:/])~/\.(?:aws|config|codex|ssh)(?:/|\b)"
    r"|\b(?:ledger_root|data_home|statement_dir|sourceRoot)[\"']?\s*[:=]\s*[\"']/)",
    re.I,
)
_CREDENTIAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{12,}"
    r"|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,})\b"
    r"|\b[A-Za-z][A-Za-z0-9+.-]*://[^\s/:'\"@]+:[^\s/'\"@]+@[^\s/'\"@]+"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/-]{20,}",
    re.I,
)
_CREDENTIAL_VALUE = re.compile(
    r"\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"secret[_-]?key|password|private[_-]?key)\b[\"']?\s*[:=][ \t]*"
    r"(?:[\"']([A-Za-z0-9][A-Za-z0-9._~+/-]{7,})[\"']"
    r"|([A-Za-z0-9][A-Za-z0-9._~+/-]{7,})(?=[ \t]*(?:$|[#;,])))",
    re.I | re.M,
)
_PLACEHOLDER = re.compile(
    r"(?:change[_-]?me|replace[_-]?me|(?:your|example|placeholder)[_-]"
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"secret[_-]?key|password|private[_-]?key|token|secret|key)(?:[_-]?here)?)",
    re.I,
)
_TEXT_ESCAPE = re.compile(r"\\(?:(?:u00|x)([0-7][0-9a-fA-F])|([/\\bfnrtv0]))")
_SIMPLE_ESCAPES = {
    "/": "/", "\\": "\\", "b": "\b", "f": "\f", "n": "\n",
    "r": "\r", "t": "\t", "v": "\v", "0": "\0",
}
_EMBEDDED_DATA = re.compile(r"\bdata:[\w.+/-]+(?:;[\w.+/=-]+)*;base64,([A-Za-z0-9+/=]+)", re.I)
_TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")


def _validate_relative(path: str, *, directory: bool = False) -> None:
    if not isinstance(path, str) or not path or path.startswith("~"):
        raise GuardError("UNSAFE_PATH")
    if unicodedata.normalize("NFC", path) != path:
        raise GuardError("UNSAFE_PATH")

    hidden = _HIDDEN_DIRECTORIES if directory else _HIDDEN_FILES
    parts = path.split("/")
    for part in parts:
        if (
            not part or part in {".", ".."} or part != part.strip() or part.endswith(".")
            or any(char in '<>:"\\|?*' or unicodedata.category(char).startswith("C") for char in part)
            or _DEVICE_NAME.fullmatch(part.partition(".")[0].rstrip())
        ):
            raise GuardError("UNSAFE_PATH")
        if part.startswith(".") and path not in hidden:
            raise GuardError("HIDDEN_PATH")
        if (
            _PRIVATE_MARKER.search(part)
            or PurePosixPath(part).suffix.lower() in _PRIVATE_SUFFIXES
            or ((directory or path not in _PROGRAM_PATHS_WITH_PRIVATE_NAMES) and (
                part.lower().strip("_").replace("_", "-") in _PRIVATE_NAMES
                or _PRIVATE_COMPONENT.match(part)
            ))
        ):
            raise GuardError("PRIVATE_PATH")


def validate_path(path: str) -> None:
    """Validate an exact relative POSIX path from the release inventory."""
    _validate_relative(path)


def _validate_text(text: str) -> None:
    if _PRIVATE_MARKER.search(text):
        raise GuardError("PRIVATE_MARKER")
    if _LOCAL_PATH.search(text):
        raise GuardError("LOCAL_PATH")
    if _CREDENTIAL.search(text) or any(
        not _PLACEHOLDER.fullmatch(match.group(1) or match.group(2))
        for match in _CREDENTIAL_VALUE.finditer(text)
    ):
        raise GuardError("CREDENTIAL_CONTENT")


def _decode_escape(match: re.Match) -> str:
    return chr(int(match.group(1), 16)) if match.group(1) else _SIMPLE_ESCAPES[match.group(2)]


def _inspect_text(text: str, *, depth: int = 0) -> None:
    _validate_text(text)
    percent_decoded = unquote(text)
    if percent_decoded != text:
        _validate_text(percent_decoded)
    expanded = _TEXT_ESCAPE.sub(_decode_escape, percent_decoded)
    if expanded != percent_decoded:
        _validate_text(expanded)
    for match in _EMBEDDED_DATA.finditer(expanded):
        if depth == 2:
            raise GuardError("UNAPPROVED_BINARY")
        try:
            payload = base64.b64decode(match.group(1), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise GuardError("UNAPPROVED_BINARY") from None
        if _TEXT_CONTROL.search(payload):
            raise GuardError("UNAPPROVED_BINARY")
        _inspect_text(payload, depth=depth + 1)


def validate_bytes(path: str, data: bytes) -> None:
    """Check text, generated resources, and the single reviewed opaque asset."""
    validate_path(path)
    pinned = _PINNED_BINARY_SHA256.get(path)
    if pinned is not None:
        if not data.startswith(b"wOF2") or hashlib.sha256(data).hexdigest() != pinned:
            raise GuardError("UNAPPROVED_BINARY")
        return
    if PurePosixPath(path).suffix.lower() in _BINARY_SUFFIXES:
        raise GuardError("UNAPPROVED_BINARY")
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise GuardError("UNAPPROVED_BINARY") from None
    if _TEXT_CONTROL.search(decoded):
        raise GuardError("UNAPPROVED_BINARY")
    _inspect_text(decoded)


def _check_inventory(expected: dict[str, str]) -> set[str]:
    directories = set()
    spellings = {}
    for path, digest in expected.items():
        validate_path(path)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise GuardError("INVALID_DIGEST")
        parents = {parent.as_posix() for parent in PurePosixPath(path).parents if parent.parts}
        directories.update(parents)
        for node in {path} | parents:
            spelling = unicodedata.normalize("NFC", node.casefold())
            if spellings.setdefault(spelling, node) != node:
                raise GuardError("PATH_COLLISION")
    if directories.intersection(expected):
        raise GuardError("PATH_COLLISION")
    return directories


def _check_type(info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
        raise GuardError("LINK")
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise GuardError("SPECIAL_FILE")


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def _open_node(name: str | Path, info: os.stat_result, *, parent: int | None = None) -> int:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if stat.S_ISDIR(info.st_mode):
        flags |= os.O_DIRECTORY
    descriptor = os.open(name, flags, dir_fd=parent)
    try:
        opened = os.fstat(descriptor)
        _check_type(opened)
        if _fingerprint(opened) != _fingerprint(info):
            raise GuardError("TREE_CHANGED")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _verify_directory(
    descriptor: int, info: os.stat_result, prefix: str, directories: set[str],
    expected: dict[str, str], found: dict[str, str],
) -> None:
    with os.scandir(descriptor) as entries:
        children = sorted(entries, key=lambda entry: entry.name)
    for entry in children:
        relative = prefix + entry.name
        child_info = entry.stat(follow_symlinks=False)
        _check_type(child_info)
        directory = stat.S_ISDIR(child_info.st_mode)
        _validate_relative(relative, directory=directory)
        if directory:
            if relative not in directories:
                raise GuardError("UNEXPECTED_PATH")
            child = _open_node(entry.name, child_info, parent=descriptor)
            try:
                _verify_directory(child, child_info, relative + "/", directories, expected, found)
            finally:
                os.close(child)
        else:
            if relative not in expected:
                raise GuardError("UNEXPECTED_PATH")
            child = _open_node(entry.name, child_info, parent=descriptor)
            with os.fdopen(child, "rb") as stream:
                data = stream.read()
                if _fingerprint(os.fstat(stream.fileno())) != _fingerprint(child_info):
                    raise GuardError("TREE_CHANGED")
            validate_bytes(relative, data)
            digest = hashlib.sha256(data).hexdigest()
            if digest != expected[relative]:
                raise GuardError("DIGEST_MISMATCH")
            found[relative] = digest
    if _fingerprint(os.fstat(descriptor)) != _fingerprint(info):
        raise GuardError("TREE_CHANGED")


def verify_tree(root: Path, expected: dict[str, str]) -> dict[str, str]:
    """Verify exact file membership and content without following staging-tree links."""
    directories = _check_inventory(expected)
    if os.open not in os.supports_dir_fd or os.scandir not in os.supports_fd:
        raise GuardError("UNSUPPORTED_FILESYSTEM")
    try:
        info = root.lstat()
        _check_type(info)
        if not stat.S_ISDIR(info.st_mode):
            raise GuardError("INVALID_ROOT")
        descriptor = _open_node(root, info)
        found: dict[str, str] = {}
        try:
            _verify_directory(descriptor, info, "", directories, expected, found)
        finally:
            os.close(descriptor)
    except (OSError, RecursionError):
        raise GuardError("UNREADABLE_TREE") from None
    if found.keys() != expected.keys():
        raise GuardError("MISSING_PATH")
    return dict(sorted(found.items()))
