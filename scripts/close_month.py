"""Monthly ledger CLI.

Use close_month.py YYYY-MM [extract|apply|close|book|all].
Without a stage, extract, apply and close run in sequence when confirmation
is complete. A scope can be supplied to extract and all with --sources-json.
"""
from functools import partial, wraps
import json
import os
from pathlib import Path
import re
import subprocess
import sys

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT / "scripts"))
sys.path.insert(0, str(CODE_ROOT))

from core.adapters import month_console
from core.adapters.root_lock import locked_workspace
from core.adapters import extraction_archive as extract_archive
from core.application import month_extract, month_inputs, month_issue, month_review
from scripts import monthly_runtime as monthly
from core.contracts.errors import Busy, CloseError, SourceRecoveryStartupError
from core.contracts.period import month_last_day
from core.application.execution_context import current as _active_context, using as using_context
from core.composition.execution_context import workspace_context
from core.contracts.queue_identity import txn_id

from core.accounting_audit import BALANCE_EXCLUDE
from scripts.monthly_runtime import MARK_IN, MARK_OUT, apply_override
from functools import partial
from core.application.month_extract import deactivate_api_sources
from core.application.month_inputs import (
    API_SECRETS, SNAPSHOT_API, SNAPSHOT_DERIVED, SNAPSHOT_META, date_of_month_start,
    extracted_balances, extracted_prices,
    is_api_snapshot, parse_extracted, split_balances,
)
from core.application.month_review import (
    BALANCE_EXTRA_PREFIXES, read_alipayhk_report, read_enrich_report, read_window_report, scan_items,
)
from core.application.post_decisions import DURABLE_COST, NOTE_META

UNCATEGORIZED = ("Expenses:Uncategorized", "Income:Uncategorized")
DURABLE_FALLBACK = "Expenses:Shopping"


def resolve_root():
    """Honor an explicit CLI root first, then the registered main workspace."""
    env = os.environ.get("LEDGER_ROOT")
    if env:
        return Path(env)
    from core.workspaces import main_root
    return main_root(CODE_ROOT)


# Compatibility for direct in-process calls. The real CLI and worker both
# supply a concrete LedgerContext at their entry point.
ROOT = None


def current_context():
    return _active_context() or workspace_context(ROOT if ROOT is not None else resolve_root(), CODE_ROOT)


def execute_context(context, scope=None, *, offline=None):
    if offline is None:
        offline = os.environ.get("LEDGER_CORRECTION_OFFLINE") == "1"
    return monthly.execute(context, scope, offline=offline)


def stage_extract(month, scope=None):
    return monthly.extract(current_context().for_operation(month, "extract"), scope)


def stage_apply(month):
    return monthly.apply(current_context().for_operation(month, "apply"))


def stage_close(month, *, offline=None):
    context = current_context().for_operation(month, "close")
    return execute_context(context, offline=offline)


def _stages(month, stage, scope=None):
    return execute_context(current_context().for_operation(month, stage), scope)


def _run_child(cmd, *, env):
    return month_console.run_child(current_context().code_root, cmd, env=env)


def run(*args, exe=None, extra_env=None):
    context = current_context()
    return month_console.run(context.root, context.code_root, *args, exe=exe, extra_env=extra_env)


def derive_api_balances(month, sections, *, entries=None):
    if entries is None:
        if not month_inputs._derive_scope(sections):
            return []
        entries = month_inputs.load_for_month(current_context().root, month_reads=monthly.queries.month_reads,
                                             say=say, debug=debug)
    return month_inputs.derive_api_balances(month, sections, entries=entries)


def _load_for_derive(month, purpose="推导期末断言", *, transaction=False):
    return month_inputs.load_for_month(current_context().root, purpose, transaction=transaction,
                                       month_reads=monthly.queries.month_reads, say=say, debug=debug)


def _at_compatibility_root(function):
    @wraps(function)
    def call(*args, **kwargs):
        return function(current_context().root, *args, **kwargs)
    return call


say = month_console.say
debug = month_console.debug
importer_versions = extract_archive.importer_versions
_read_sections = monthly.queries.month_reads.extracted_sections
extracted_sources = partial(_read_sections, legacy_posting_names=True)
extract_digest = partial(month_inputs.extract_digest, read_sections=_read_sections)
write_extract_trailer = partial(month_inputs.write_extract_trailer, read_sections=_read_sections, say=say, debug=debug)
bean_check = _at_compatibility_root(partial(month_inputs.bean_check, debug=debug))
merged_extracted = _at_compatibility_root(partial(month_inputs.merged_extracted, say=say, policy_files=monthly.queries.report_files.policy_files,source_reads=monthly.queries.source_reads))
require_current_extraction = _at_compatibility_root(month_inputs.require_current_extraction)
balance_placeholders = _at_compatibility_root(partial(month_review.balance_placeholders, policy_files=monthly.review_files.policy_files))
queue_path = _at_compatibility_root(month_review.queue_path)
generate_queue = _at_compatibility_root(partial(month_review.generate_queue, lock=locked_workspace, review_files=monthly.review_files))
_generate_queue_locked = _at_compatibility_root(partial(month_review._generate_queue_locked, review_files=monthly.review_files))
reconcile_line = _at_compatibility_root(partial(month_review.reconcile_line, say=say))
prior_extract_state = _at_compatibility_root(partial(month_review.prior_extract_state, debug=debug, month_reads=monthly.queries.month_reads,
                                                     policy_files=monthly.queries.report_files.policy_files,
                                                     source_reads=monthly.queries.source_reads))
unresolved_count = _at_compatibility_root(partial(month_review.unresolved_count,refund_files=monthly.queries.refund_files))
matching_report_path = _at_compatibility_root(month_review.matching_report_path)
write_matching_report = _at_compatibility_root(
    partial(month_review.write_matching_report, diagnose=monthly.diagnose, review_files=monthly.review_files, say=say, debug=debug))
write_alipayhk_report = _at_compatibility_root(partial(month_review.write_alipayhk_report, review_files=monthly.review_files, say=say))
enrich_report_path = _at_compatibility_root(month_review.enrich_report_path)
write_enrich_report = _at_compatibility_root(partial(month_review.write_enrich_report, review_files=monthly.review_files, say=say, debug=debug))
archive_review = _at_compatibility_root(partial(monthly.review_files.archive, debug=debug))
extract_archive_dir = _at_compatibility_root(extract_archive.extract_archive_dir)
archive_extract = _at_compatibility_root(extract_archive.archive_extract)
month_is_versioned = _at_compatibility_root(extract_archive.month_is_versioned)
prune_extract_archives = _at_compatibility_root(extract_archive.prune_extract_archives)
balance_lines = _at_compatibility_root(monthly.balance_lines)
month_file = _at_compatibility_root(monthly.month_file)
cleanup_stale_secret_copies = _at_compatibility_root(monthly.cleanup_stale_secret_copies)
activate_api_sources = _at_compatibility_root(monthly.activate_api_sources)
bill_inputs = _at_compatibility_root(month_extract.bill_inputs)
notes_report_path = _at_compatibility_root(month_issue.notes_report_path)
write_notes_report = _at_compatibility_root(monthly.write_notes_report)
_prices_ready = _at_compatibility_root(monthly.prices_ready)


def main():
    """CLI 入口。**唯一**把 CloseError 翻译成进程退出的地方。

    各 stage 一律 raise（进程内调用者接得住）；退出码与 stderr 文案由
    `CloseError.exit_arg()` 还原成迁移前那次 `sys.exit(...)` 的实参，
    所以 `close.ps1` / `core/runs.py` / 界面上看到的东西一个字节没变。
    """
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    month = sys.argv[1]
    stage = sys.argv[2] if len(sys.argv) > 2 else "all"
    scope = None
    if len(sys.argv) > 3:
        if len(sys.argv) != 5 or sys.argv[3] != "--sources-json" or stage not in ("extract", "all"):
            sys.exit("来源范围只用于识别任务。")
        try:
            scope = json.loads(sys.argv[4])
        except ValueError:
            sys.exit("来源范围格式无效。")
        if not isinstance(scope, dict):
            sys.exit("来源范围格式无效。")
    assert re.fullmatch(r"[0-9]{4}-[0-9]{2}", month), f"月份格式应为 YYYY-MM: {month}"
    context = workspace_context(resolve_root(), CODE_ROOT, month, stage, os.environ.get('LEDGER_RUN_ID'))
    try:
        from core.composition.month_commands import run_cli
        return run_cli(context, lambda: execute_context(context, scope), lock=locked_workspace, queries=monthly.queries)
    except CloseError as exc:
        _exit(exc)
    except SourceRecoveryStartupError as exc:
        sys.exit(str(exc))
    except Busy as exc:
        sys.exit(str(exc))



def _exit(e):
    """CloseError → 进程退出。维护者细节（路径/命令行）先按调试级打出，
    文案本身（产品语言）照旧交给 `sys.exit` 写 stderr。"""
    if e.debug:
        debug(e.debug)
    sys.exit(e.exit_arg())


if __name__ == "__main__":
    main()
