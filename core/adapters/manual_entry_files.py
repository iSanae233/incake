"""Render and replace one physical manual voucher block and its include."""
from core import blocks
from core.adapters.root_lock import locked_workspace
from core.contracts import operation_paths
from core.contracts.errors import CorrectionError
from core.contracts.month_files import empty_auto_month_text
from core.contracts.period import correction_month
from core.domain.manual_block import _marks


def write_chunks(root, month, chunks):
    month = correction_month(month)
    with locked_workspace(root) as root:
        target = operation_paths.month_file(root,month)
        main = root/'main.bean'
        if target.resolve()!=target or main.resolve()!=main:
            raise CorrectionError('手工分录文件不属于该账本范围。',code='posting_path_invalid',status=409)
        _write_chunks(root,month,chunks)


def _write_chunks(root, month, chunks):
    """整块重写手工区（块内容 = 传进来的这些块，按序）。"""
    mf = operation_paths.month_file(root, month)
    _seed_month_file(root, month)
    body = []
    for i, c in enumerate(chunks):
        if i:
            body.append("")
        body.extend(c.splitlines())
    mark_in, mark_out = _marks(month)
    blocks.write_appended_block(
        mf, mark_in, mark_out, body,
        header=f"; {month} 序时账（自动块由 close_month.py 维护）")
    blocks.ensure_month_include(root, month)


def _seed_month_file(root, month):
    ""






    mf = operation_paths.month_file(root, month)
    if mf.exists() and mf.read_text(encoding="utf-8").strip():
        return
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text(empty_auto_month_text(month),encoding="utf-8",newline="\n")
