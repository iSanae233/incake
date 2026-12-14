"""Load compatible policy documents and an observed workspace input pair."""
import base64
from contextlib import ExitStack, contextmanager
from pathlib import Path

import yaml

from core.adapters import policy_publication_state as publication, publication_storage
from core.adapters.read_storage import FileReadStorage, file_ref, observe_path_binding
from core.adapters.root_binding import FileRootBinding
from core.contracts import request_memo
from core.contracts.storage_values import ReadChangedError


_storage = FileReadStorage()
_roots = FileRootBinding()
_compatibility = {}


def _compatibility_read(ref, *, fresh, optional, decode, generation):
    """Keep the legacy cache by exact logical spelling and the real file bytes."""
    if optional and _storage.probe(ref).revision.kind == 'missing':
        return decode({})
    if request_memo.active():
        def load():
            try:
                return _storage.read_yaml(ref).value
            except OSError as error:
                if error.filename is not None:
                    error.filename = ref.original_path
                raise
        key = (ref.physical_path,generation)
        value = load() if fresh else request_memo.memo('policy-document',key,load,copy=True)
        return decode(value or {})

    try:
        blob = _storage.read_blob(ref)
    except OSError as error:
        if error.filename is not None:
            error.filename = ref.original_path
        raise
    revision = blob.revision.content_revision
    key = (ref.original_path,decode)
    previous = _compatibility.get(key)
    if fresh or previous is None or previous[0] != revision:
        text = blob.data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
        previous = (revision,decode(yaml.safe_load(text) or {}))
        _compatibility[key] = previous
    return previous[1]


def _policy_value(value):
    return value


def _configured_roots(ref):
    paths = (Path(ref.logical_path),Path(ref.physical_path))
    return tuple(dict.fromkeys(p.parent.parent.resolve() for p in paths
                              if p.parent.name=='config' and p.name in ('policy.yaml','policy-changes.yaml')))


def _read_document(path, *, fresh, optional, decode):
    ref = file_ref(path)
    with ExitStack() as stack:
        generations = tuple(stack.enter_context(publication.reading(root)) for root in _configured_roots(ref))


        observe_path_binding(path,ref.physical_path)
        value = _compatibility_read(ref,fresh=fresh,optional=optional,decode=decode,
                                    generation=generations if any(generations) else None)
        if file_ref(path)!=ref:
            raise ReadChangedError('Policy file binding changed during the read')
        return value


def read_policy(path, *, fresh=False):
    return _read_document(path,fresh=fresh,optional=False,decode=_policy_value)


def read_changes(path, order, *, fresh=False):
    return _read_document(path,fresh=fresh,optional=True,decode=order)


@contextmanager
def _workspace(root):
    binding = _roots.fresh_root(root)
    with publication.reading(binding.path):
        yield binding.path
        if _roots.fresh_root(root)!=binding:
            raise ReadChangedError('Policy workspace binding changed during the read')


def _policy_ref(root, name):
    ref = file_ref(root/'config'/name,root=root)
    if not Path(ref.physical_path).is_relative_to(root):
        raise ReadChangedError('Policy input resolves outside its ledger workspace')
    return ref


def _read_bound(ref, *, optional):
    probe = _storage.probe(ref)
    if optional and probe.revision.kind=='missing':
        if _storage.probe(ref)!=probe or file_ref(ref.original_path,root=ref.root.identity)!=ref:
            raise ReadChangedError('Policy input changed during the read')
        return None
    return _storage.read_yaml(ref).value


def read_root_policy(root):
    with _workspace(root) as root:
        return _read_bound(_policy_ref(root,'policy.yaml'),optional=False) or {}


def read_optional_policy(root):
    with _workspace(root) as root:
        return _read_bound(_policy_ref(root,'policy.yaml'),optional=True)


def read_root_changes(root):
    with _workspace(root) as root:
        return _read_bound(_policy_ref(root,'policy-changes.yaml'),optional=True) or {}


def read_source_pair(root):
    """Read the source policy, its same-root template fallback and amendments."""
    with _workspace(root) as physical:
        return _read_pair(physical, allow_template=True)


def bootstrap_policy(path):
    """Only initialize legacy module defaults with the prior approved bytes."""
    ref = file_ref(path)
    for root in _configured_roots(ref):
        pending = publication.read(root)['pending']
        if pending is None:
            continue
        try:
            approved = base64.b64decode(pending['bootstrap'],validate=True)
            expected = pending['files']['config/policy.yaml']['before_hash']
            if pending['root']!=_roots.fresh_root(root).identity or publication_storage.hash_bytes(approved)!=expected:
                raise ValueError('unproved bootstrap document')
        except (KeyError,ValueError,TypeError) as error:
            raise publication.interrupted(detail='无法核实发布前的政策文件，请保留记录后核对。') from error
        if file_ref(path)!=ref:
            raise ReadChangedError('Startup policy binding changed during the read')
        return yaml.safe_load(approved.decode('utf-8')) or {}
    return read_policy(path)



def read_pair(root, *, missing_projection=False):
    """Verify the policy, amendment, and physical root in one observation."""
    with _workspace(root) as physical:
        return _read_pair(physical, missing_projection=missing_projection)


def _read_pair(root, *, allow_template=False, missing_projection=False):
    document, changes = _observe_pair(
        root, _storage.read_yaml, allow_template=allow_template, missing_projection=missing_projection)
    return ((document.value or {}) if document else {},
            (changes.value or {}) if changes else {})


def read_revision_documents(root):
    """Observe the exact document bytes that identify the policy shown to a user."""
    with _workspace(root) as physical:
        policy, changes = _observe_pair(physical, _storage.read_blob)
        return {"config/policy.yaml": policy.data,
                "config/policy-changes.yaml": changes.data if changes else None}


def _observe_pair(root, read, *, allow_template=False, missing_projection=False):
    policy_ref = _policy_ref(root,'policy.yaml')
    changes_ref = _policy_ref(root,'policy-changes.yaml')
    missing = []
    reads = []

    def observe(ref, *, optional):
        observed = _storage.probe(ref)
        if optional and observed.revision.kind == 'missing':
            missing.append((ref,observed))
            return None
        item = read(ref)
        reads.append(item)
        return item

    document = observe(policy_ref,optional=allow_template or missing_projection)
    if document is None and allow_template:
        document = observe(_policy_ref(root,'policy-template.yaml'),optional=True)
    changes = observe(changes_ref,optional=True)
    if (any(not _storage.valid(item.proof) for item in reads)
            or any(ref != _policy_ref(root,Path(ref.original_path).name)
                   or observed != _storage.probe(ref) for ref,observed in missing)):
        raise ReadChangedError('Policy or amendments changed while reading the ledger configuration')
    return document, changes


def discard_tree(root):
    """Drop cached documents for a completed disposable policy tree."""
    directory = _roots.fresh_root(root).path
    for key in tuple(_compatibility):
        if Path(key[0]).resolve().is_relative_to(directory):
            _compatibility.pop(key,None)


class FilePolicyInputs:
    """The fixed policy reads supplied to an identified current or frozen root."""
    projection = staticmethod(read_root_policy)
    optional_projection = staticmethod(read_optional_policy)

    def amendments(self, root):
        from core.domain.accounting_policy import ordered_changes

        return ordered_changes(read_root_changes(root))

    def pair(self, root, *, missing_projection=False):
        from core.domain.accounting_policy import ordered_changes

        document, history = read_pair(root, missing_projection=missing_projection)
        return document, ordered_changes(history)

    def source_pair(self, root):
        from core.domain.accounting_policy import ordered_changes

        document, history = read_source_pair(root)
        return document, ordered_changes(history)

    def currencies(self, root):
        from core.domain.accounting_policy import currencies

        return currencies(self.optional_projection(root) or {})

    def technical_equity(self, root):
        from core.domain.accounting_policy import setting

        return setting(self.optional_projection(root) or {},'fx.technical_equity','Equity:FXTranslation')

    def matching_mode(self, root):
        from core.domain.policy_rules import matching_merge_mode

        try:
            document = self.optional_projection(root)
        except ReadChangedError:
            raise
        except (OSError, ValueError, yaml.YAMLError):
            document = None
        return matching_merge_mode(document or {})

    def unit_cost(self, root):
        from core.domain.accounting_policy import unit_cost

        return unit_cost(self.optional_projection(root) or {})

    def snapshot_accounts(self, root):
        from core.domain.accounting_policy import snapshot

        try:
            return set(snapshot(self.optional_projection(root) or {}))
        except ReadChangedError:
            raise
        except (OSError,TypeError,ValueError,yaml.YAMLError):
            return set()
