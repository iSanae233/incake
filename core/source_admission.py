"""Fresh source selection and phase validation over durable evidence."""

from core.contracts import request_memo
from core import source_rules
from core.source_catalogue import catalogue
from core.contracts.source_evidence import error
from core.source_status import completeness


@request_memo.fresh()
def validate_scope(root, month, scope, *, identify_workspace, reads):
    rows, revision, index = catalogue(root, month, identify_workspace=identify_workspace, reads=reads)
    return source_rules.validate_scope(rows, revision, scope), rows, index


@request_memo.fresh()
def require_stage(root, month, stage, *, queries):
    state = completeness(root, month, for_admission=True, queries=queries)
    if state is not None and not state[f"can_{stage}"]:
        blocker = next(row for row in state["blockers"] if stage in row["stages"])
        raise error(blocker["detail"], code=blocker["code"])
