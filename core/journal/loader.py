"""Load a text journal. No global entry cache, command execution or workspace lookups."""
from collections import deque
from datetime import date
import glob
from hashlib import sha256
from importlib import import_module
from importlib.machinery import PathFinder
import os
from pathlib import Path
import sys
from textwrap import dedent as unindent

from . import booking
from .core import data
from .parser import parser
from .parser.options import defaults
from .utils import encryption


ENGINE_ABI = "incake-journal-1"


class LoadError(booking.ValidationError):
    pass


def _issue(filename, message, lineno=0):
    return LoadError(data.new_metadata(filename, lineno), message, None)


def _document_files(entries, options):
    seen = {e.filename for e in entries if isinstance(e, data.Document)}
    base = Path(options['filename']).parent
    for directory in options.get('documents', ()):
        root = base / directory
        if not root.is_dir():
            continue
        for parent, dirs, files in os.walk(root):
            dirs.sort()
            parts = Path(parent).relative_to(root).parts
            if len(parts) < 2:
                continue
            for name in sorted(files):
                path = str(Path(parent) / name)
                if len(name) < 10 or path in seen:
                    continue
                try:
                    day = date.fromisoformat(name[:10])
                except ValueError:
                    continue
                seen.add(path)
                yield data.Document(data.new_metadata(options['filename'], 0), day,
                                    ':'.join(parts), path, data.EMPTY_SET, data.EMPTY_SET)


def _extension(name, sources):
    # Only application-installed extensions may run. A journal cannot append its
    # own path, nor nominate code next to itself via an implicit cwd import.
    if not name or not all(part.isidentifier() for part in name.split('.')):
        raise ValueError("Invalid journal extension")
    loaded = sys.modules.get(name)
    if loaded is not None:
        location = getattr(loaded, "__file__", None)
    else:
        top = name.partition('.')[0]
        spec = PathFinder.find_spec(top)
        if not spec or not spec.origin:
            raise ValueError(f"Unknown journal extension {name}")
        location = spec.origin
    if location:
        origin = Path(location).resolve()
        if any(origin.is_relative_to(Path(src).resolve().parent) for src in sources):
            raise ValueError("Loading an extension from a journal directory is not supported")
    return loaded if loaded is not None else import_module(name)


def _transform(entries, options):
    errors = []
    filename = options['filename']
    if options.get("insert_pythonpath") or options.get('plugin_processing_mode') != 'default':
        errors.append(_issue(filename, "Unsupported journal extension settings"))
    if options.get("account_rounding"):
        errors.append(_issue(filename, "Implicit rounding account is not supported"))
    if options.get('documents'):
        entries = data.sorted([*entries, *_document_files(entries, options)])
    for entry in entries:
        if isinstance(entry, data.Document) and not Path(entry.filename).is_file():
            errors.append(LoadError(entry.meta, f"File does not exist: {entry.filename}", entry))
    for name, config in options.get('plugin', ()):
        try:
            module = _extension(name, options['include'])
            for callback in module.__plugins__:
                f = getattr(module, callback) if isinstance(callback, str) else callback
                args = () if config is None else (config,)
                entries, issues = f(entries, options, *args)
                errors.extend(issues)
                entries = data.sorted(entries)
        except (ImportError, AttributeError, ValueError, TypeError) as error:
            errors.append(_issue(filename, f"Cannot run journal extension {name}: {error}"))
    entries, issues = booking.pad(entries, options)
    return entries, errors + issues


def _read_sources(filename, text, encoding):
    """Breadth-first includes, stable line order, logical filenames in metadata."""
    queue = deque([(filename, text)])
    heading = defaults(filename)
    entries, errors = [], []
    seen = set()
    visited = set()
    digest = sha256()
    while queue:
        name, contents = queue.popleft()
        if name in seen:
            errors.append(_issue(name, f"Duplicate filename parsed: {name}"))
            continue
        if name != "<string>":
            seen.add(name)
        try:
            if contents is None:
                path = Path(name)
                if not path.is_file():
                    raise ValueError(f"File not found: {name}")
                physical = path.resolve()
                if physical in visited:
                    raise ValueError(f"Repeated physical input: {name}")
                visited.add(physical)
                contents = (encryption.read_encrypted_file(name) if encryption.is_encrypted_file(name)
                            else path.read_bytes().decode(encoding or "utf-8"))
            elif isinstance(contents, bytes):
                contents = contents.decode(encoding or 'utf-8')
            parsed, issues, options = parser.parse_string(contents, report_filename=name, dedent=False)
        except (OSError, ValueError, UnicodeError, RuntimeError) as error:
            errors.append(_issue(name, str(error)))
            continue
        digest.update(name.encode('utf-8', 'surrogateescape') + b'\0')
        digest.update(contents.encode('utf-8') + b'\0')
        entries.extend(parsed)
        errors.extend(issues)
        if name == filename:
            heading = options
        else:
            heading['operating_currency'].extend(options.get('operating_currency', ()))
            heading['plugin'].extend(options.get('plugin', ()))
            heading['commodities'].update(options.get('commodities', ()))
        for pattern in options.get('include', ()):
            match = os.path.join(os.path.dirname(name), pattern)
            matches = sorted(glob.glob(match, recursive=True))
            if not matches:
                errors.append(_issue(name, f"File glob does not match any files: {pattern}"))
            for child in matches:
                queue.append((os.path.abspath(child), None))
    heading['include'] = sorted(seen)
    heading['filename'] = filename
    heading['input_hash'] = digest.hexdigest()
    return data.sorted(entries), errors, heading


def _load(filename, text=None, *, encoding=None, log_errors=None, extra_validations=None):
    entries, errors, options = _read_sources(filename, text, encoding)
    entries, issues = booking.book(entries, options)
    errors.extend(issues)
    entries, issues = _transform(entries, options)
    errors.extend(issues)
    entries, issues = booking.validate(entries, options)
    errors.extend(issues)
    for check in extra_validations or ():
        errors.extend(check(entries, options))
    if log_errors and errors:
        from .parser import printer
        printer.print_errors(errors, file=log_errors)
    return entries, errors, options


def _uncached_load_file(filename, log_timings=None, log_errors=None, extra_validations=None, encoding=None):
    return _load(filename, encoding=encoding, log_errors=log_errors, extra_validations=extra_validations)


def load_file(filename, log_timings=None, log_errors=None, extra_validations=None, encoding=None):
    path = os.path.abspath(os.path.expandvars(os.path.expanduser(os.fspath(filename))))
    return _uncached_load_file(path, log_timings, log_errors, extra_validations, encoding)


def load_string(string, log_timings=None, log_errors=None, extra_validations=None,
                dedent=False, encoding=None):
    if dedent:
        string = unindent(string.decode(encoding or "utf-8") if isinstance(string, bytes) else string)
    return _load("<string>", string, encoding=encoding, log_errors=log_errors,
                 extra_validations=extra_validations)
