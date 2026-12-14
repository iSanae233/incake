"""Project source scope and completeness from the catalogue and durable evidence."""
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from core.contracts import request_memo
from core import month_activity, source_rules
from core.contracts.period import calendar_at, correction_month
from core.source_catalogue import catalogue
from core.source_input_snapshot import dependencies_changed
from core.source_rules import block as _block
from core.application import month_qualification


def completeness(root, month, *, rows=None, index=None, changed_dependencies=None, _as_of=None,
                 for_admission=False, queries, reconciliation=None):
    from core.application import extraction_versions as extract_versions
    root = Path(root)
    today = date.today() if _as_of is None else date.fromisoformat(str(_as_of))
    aggregate = root / "ledger" / f"extracted-{month}.bean"
    reads = queries.source_reads
    if reconciliation is None:
        reconciliation = month_qualification.account_status(root, month, queries=queries)
    managed = month_qualification.required_accounts(reconciliation)
    pending = reconciliation.get("manual_csv_pending")
    prepaid_due = False
    manual_only = False
    if rows is None:
        index = reads.read_index(root, month)
        if for_admission and not managed and not pending and index is None and not reads.attempts_exist(root, month):
            prepaid_due = month_activity.prepaid_activity(root, month, queries=queries)
            if not prepaid_due and not aggregate.is_file():
                return None
        if managed or index is not None or prepaid_due or aggregate.is_file() or reads.attempts_exist(root, month):
            rows, _, index = catalogue(root, month, identify_workspace=queries.scopes.root_key, reads=queries.source_reads)
    attempts = reads.read_attempts(root, month)
    legacy_present = aggregate_current = versions_outdated = changed = False
    start = month + "-01"
    calendar = calendar_at(month, today)
    end = (date.fromisoformat(calendar["earliest_close_on"]) - timedelta(days=1)).isoformat()
    ended = calendar["phase"] == "ended"
    if index is None:
        legacy_present = (aggregate.is_file() or queries.month_reads.month_path(root, month).is_file()
                          or queries.month_reads.is_closed(root, month, today))
        if not legacy_present and not reads.attempts_exist(root, month):
            if queries.observes_apply_status(root):
                blocked = _block('apply_recovery_required', '账本上次入账尚待恢复，暂不能核实本期活动。',
                                 ['review', 'apply', 'close'])
                return dict(can_review=False, can_apply=False, can_close=False, blockers=[blocked], advisories=[])
            legacy_present = month_activity.effective_source_activity(root, month, queries=queries)
            if not legacy_present:
                prepaid_due = prepaid_due or month_activity.prepaid_activity(root, month, queries=queries)
                if prepaid_due and rows is None:
                    rows, _, _ = catalogue(root, month, identify_workspace=queries.scopes.root_key, reads=queries.source_reads)
        if legacy_present:
            failed = {key for key, result in attempts.get("sources", {}).items() if result.get("outcome") == "failed"}
            if failed and rows is None:
                rows, _, _ = catalogue(root, month, identify_workspace=queries.scopes.root_key, reads=queries.source_reads)
        if managed and not aggregate.is_file():
            # A handwritten month or an issued edition is not proof that a
            # removed automatic extraction was never adopted. Do not give the
            # scheduled-amortization exception authority over missing evidence.
            legacy_present = prepaid_due = False
            manual_only = _manual_scope(root, month, rows, attempts, reconciliation, managed, queries)
    else:
        revision = reads.aggregate_digest(root, month)
        aggregate_current = revision is not None and revision == index.get("aggregate")
        if aggregate_current:
            versions_outdated = bool(extract_versions.check(root, month, aggregate, for_write=True)["flag"])
        changed = dependencies_changed(root, month, index, source_reads=reads) if changed_dependencies is None else changed_dependencies
    state = source_rules.completeness(source_rules.CompletenessInputs(
        rows, index, attempts, legacy_present, aggregate_current, versions_outdated,
        changed, start, end, ended, prepaid_due, manual_only))
    if manual_only:
        state["manual_only"] = True
    if pending:
        state["can_close"] = False
        state["blockers"].append(_block(pending["code"], pending["detail"], ["close"]))
    if managed and for_admission and index is None and aggregate.is_file() and state["can_close"]:
        # The legacy aggregate has no scoped index to validate its adopted
        # files and auxiliary dependencies. The same evidence drives the UI.
        from core.source_input_changes import adopted_inputs_changed, input_changes
        changes = input_changes(root, month, aggregate, is_closed=queries.month_reads.is_closed,
                                source_reads=reads, source_context=(None, False))
        if (adopted_inputs_changed(changes, rows)
                or extract_versions.check(root, month, aggregate, for_write=True)["flag"]):
            state["can_close"] = False
            state["blockers"].append(_block("source_stale", "已采用的识别依据已变化，请核对后重新识别。", ["close"]))
    adopted = next((row for row in rows or () if row["channel_id"] == "n26" and row["last_success"]), None)
    if adopted and aggregate_current and not versions_outdated:
        from core import n26_reconciliation as n26
        statement = n26.read_statement(aggregate, month)
        from core.queue_projection import project
        from core.contracts.errors import CorrectionError
        try:
            projection = project(root, month, policy_files=queries.report_files.policy_files,
                                 source_files=queries.correction_facts)
        except CorrectionError as exc:
            if exc.code != "n26_transfer_link_conflict":
                raise
            state["can_apply"] = state["can_close"] = False
            state["blockers"].append(_block(exc.code, exc.detail, ["apply", "close"], adopted["id"]))
            return state
        view = n26.statement_view(root, month, statement, queries.load(root).entries,
                                  queries=queries, projection=projection)
        if detail := n26.issue_reason(view):
            state["can_close"] = False
            state["blockers"].append(_block("n26_statement_reconciliation", detail, ["close"], adopted["id"]))
    return state


def _manual_scope(root, month, rows, attempts, reconciliation, managed, queries):
    """Only a deliberately manual book with no unverified or adopted inputs."""
    from core.application.saved_review import saved_queue
    if reconciliation.get("manual_only") is not True or attempts.get("blockers") or attempts.get("sources"):
        return False
    managed_ids = {a["account_id"] for a in managed}
    for row in rows or ():
        if (row["files"] or row.get("last_success") or row.get("_statement_error")
                or (row["required_for_close"] and not (
                    row.get("community_csv") and row.get("account_id") in managed_ids))):
            return False
    if queries.month_reads.block_filled(root, month):
        return False
    review = saved_queue(root, month)
    if queries.month_reads.month_path(root, month).is_file():
        if (queries.month_reads.manual_accounts(root, month) and not queries.month_reads.month_in_main(root, month)
                or queries.month_reads.apply_changes(root, month, review)["basis"] in ("stamp", "incomplete")):
            return False
    return not any(review.get(key) for key in ("source", "items", "overrides", "auto_balances",
                                               "n26_statement_present", "transfer_bridges"))


def input_dependency_context(root, month, *, compare_dependencies, reads):
    """Qualify the current scoped index before assessing a recognition result."""
    index = reads.read_index(root, month)
    changed = index is not None and compare_dependencies and dependencies_changed(root, month, index, source_reads=reads)
    return index, changed


@dataclass(frozen=True)
class SourceReadSnapshot:
    root: Path
    month: str
    today: str
    rows: list
    revision: str
    index: dict | None
    changed_dependencies: bool
    directory: dict
    reconciliation: dict | None = None


def read_snapshot(root, month, as_of=None, *, queries):
    """Read-owned source inputs; operational publications/leases stay fresh."""
    root = Path(root).resolve()
    correction_month(month)
    today = calendar_at(month, date.today() if as_of is None else as_of)["today"]
    def collect():
        rows, revision, index = catalogue(root, month, identify_workspace=queries.scopes.root_key, reads=queries.source_reads)
        changed = dependencies_changed(root, month, index, source_reads=queries.source_reads)
        reconciliation = month_qualification.account_status(root, month, queries=queries)
        public = directory(root, month, rows, revision, index, reconciliation=reconciliation,
                           changed_dependencies=changed, _as_of=today, queries=queries)
        return SourceReadSnapshot(root, month, today, rows, revision, index, changed, public, reconciliation)
    return request_memo.memo("source-read-snapshot", (str(root), month, today), collect, copy=True)


def sources(root, month, *, queries):
    return read_snapshot(root, month, queries=queries).directory


def directory(root, month, rows, revision, index, *, changed_dependencies=None, _as_of=None, queries,
              reconciliation=None):
    """Public projection of an already collected catalogue; never re-read it."""
    return dict(month=month, revision=revision,
                default_source_ids=source_rules.default_source_ids(rows),
                sources=[{k: v for k, v in row.items() if not k.startswith("_")} for row in rows],
                completeness=completeness(root, month, rows=rows, index=index,
                                          changed_dependencies=changed_dependencies, _as_of=_as_of, queries=queries,
                                          reconciliation=reconciliation))
