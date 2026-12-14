"""Physical adjustment block, separate from manual and automatic receipts."""
from core.journal.parser import printer

from core import blocks
from core.adapters.correction_artifacts import safe_path
from core.adapters.month_block_read import ADJUST_IN, ADJUST_OUT
from core.adapters.root_lock import locked_workspace
from core.contracts.month_files import empty_auto_month_text
from core.contracts.operation_paths import month_file
from core.contracts.period import correction_month


def replace(root, month, transactions):
    month = correction_month(month)
    with locked_workspace(root) as root:
        target = safe_path(root,month_file(root,month).relative_to(root))
        if not target.is_file() or not target.read_text(encoding='utf-8').strip():
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(empty_auto_month_text(month),encoding='utf-8',newline='\n')
        lines = [printer.format_entry(txn).rstrip()+'\n' for txn in transactions]
        blocks.write_appended_block(target,ADJUST_IN.format(month=month),ADJUST_OUT.format(month=month),lines)
        blocks.ensure_month_include(root,month)
