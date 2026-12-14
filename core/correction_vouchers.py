"""Capture exact voucher proofs for issued comparison and explicit linking."""

from core import review_inputs
from core.contracts import archive_paths
from core.application.voucher_locator import bind_saved
from core.contracts.errors import CorrectionError
from core.domain.voucher_transaction import deserialize, serialize
from core.voucher_proofs import proof_key
from core.voucher_query import voucher
from core.voucher_resolution import refs_for_month, resolve_ref
from core.voucher_snapshot import snapshot


def save_proof(root,ref,owner,*,queries,remember_voucher):
    """Finite original-voucher evidence for an explicit human link, not an archive."""
    found,txn=resolve_ref(root,ref, queries=queries)
    view=voucher(root,found['locator'], queries=queries)
    proof=dict(ref=found,transaction=serialize(txn),
        snapshot={k:view[k] for k in ('transaction','postings','entry_view','edit_values','adjustment_value')},
        as_issued=view['as_issued'])
    remember_voucher(root,owner,proof)
    return bind_saved(root,found,owner,scopes=queries.scopes)


def capture(root,ref, *, queries):
    return capture_many(root,[ref], queries=queries)[proof_key(ref)]


def capture_many(root,references, *, queries):
    """Parse each frozen month/queue once, not once per journal voucher."""
    groups={};result={}
    for ref in references:groups.setdefault((ref['month'],ref['archive']),[]).append(ref)
    for (month,archive),refs in groups.items():
        if not archive:raise CorrectionError('比较凭证没有发行版依据',code='voucher_proof_unavailable',status=409)
        frozen=archive_paths.inputs_root(root,month,archive)
        indexed={r['locator']:(r,t) for r,t in refs_for_month(root,month,archive, queries=queries)}
        names=review_inputs.account_names(frozen)
        overrides=review_inputs.read_overrides(frozen,month)
        manifest=queries.report_files.manifest(root,month,archive)
        for ref in refs:
            match=indexed.get(ref['locator'])
            if not match or match[0]!=ref:raise CorrectionError('比较凭证与冻结依据不同',code='voucher_stale',status=409)
            found,txn=match
            result[proof_key(ref)]=dict(ref=found,transaction=serialize(txn),snapshot=snapshot(root,found,txn,
                source_root=frozen,account_names=names,override=overrides.get(found['entry_id'],{}),include_entry_view=False, queries=queries),
                as_issued=dict(month=month,archive=archive,created_at=manifest['created_at']))
    return result
