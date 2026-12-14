"""Request-local reuse of read-only inputs, never a cross-request truth store.

The HTTP adapter enables this only for protected reads. Writers/CLI use the
ordinary fresh functions. YAML documents and refs are copied for mutable users;
operational publish/lease files must never be routed through this cache.
"""
import os
from pathlib import Path
from core.adapters.read_storage import FileReadStorage, file_ref, observe_path_binding
from core.adapters.root_binding import FileRootBinding
from core.contracts.storage_values import ReadChangedError, ReadKey, ReadProof, observed_dependencies
from core.contracts.request_memo import cached, scope, memo, fresh, capture, observe

_storage=FileReadStorage()
_roots = FileRootBinding()



def resolved(path):
    return _roots.read_root(path).path


def _yaml_value(path):
    try:
        # Memo hits retain this request's old observations; a parent persistent
        # model can still revalidate the original spelling's physical binding.
        ref=file_ref(path)
        if ref.physical_path!=os.path.normcase(str(resolved(path))):
            raise ReadChangedError('Requested YAML path binding changed: '+str(path))
        return _storage.read_yaml(ref).value
    except OSError as exc:
        # Dependency identity is physical; the legacy caller's error filename
        # remains the requested path, including a missing symlink alias.
        if exc.filename is not None:exc.filename=str(Path(path))
        raise


def yaml_document(path, *, revision=None):
    physical = resolved(path)
    # Different aliases may share the decoded value, yet each caller used a
    # binding that a parent read must verify independently.
    observe_path_binding(path, physical)
    key = str(physical) if revision is None else (str(physical),revision)
    return memo('yaml',key,lambda:_yaml_value(path),copy=True)


def fresh_optional_yaml(path, *, missing=None):
    ""
    ref = file_ref(path)
    if _storage.probe(ref).revision.kind == 'missing':
        return missing
    return _storage.read_yaml(ref).value


def path_kind(path):
    """Observe presence and type when a read branch actually depends on them."""
    return _storage.probe(file_ref(path)).revision.kind


def directory_members(path):
    listing = _storage.list_dir(file_ref(path))
    return tuple(Path(path) / member.name for member in listing.members)


def file_bytes(path):
    """Observe the exact bytes supplied to the caller's decoder."""
    return _storage.read_blob(file_ref(path)).data


def file_text(path):
    """Decode the observed UTF-8 bytes with normal universal-newline handling."""
    return file_bytes(path).decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')


def validate_observations(operation, observations):
    proof = ReadProof(ReadKey(operation), observed_dependencies(observations),
                      'read-context.observed.v1', False)
    if not _storage.valid(proof):
        raise ReadChangedError('Observed read inputs changed')
    observe(proof)
    return proof
