"""Observe the authoritative read basis shared by preview and execution."""
from core.month_facts import input_snapshot


def read_basis(root,draft=None,*,queries):
    from core import voucher_annotations
    facts = queries.correction_facts
    snapshots=({} if draft and voucher_annotations.only(draft) else
        {m:input_snapshot(root,m,source_reads=queries.source_reads) for m in queries.month_reads.known_months(root)})
    result=dict(root=facts.workspace_key(root),files=facts.input_fingerprints(root),inputs=snapshots,
                code=facts.program_fingerprint(),runtime=facts.execution_fingerprint())
    if draft and voucher_annotations.scoped(draft):
        result['annotation']=facts.annotation_revision(root)
    return result
