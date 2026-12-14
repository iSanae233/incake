"""Read the physical posted block in a monthly Beancount file."""
import re

from core.contracts import operation_paths
from core.domain.manual_block import (
    MANUAL_MARK_IN, MANUAL_MARK_OUT, META_ID, _block_body, _chunk_id, _marks, _parse_chunk,
)
from core import blocks, read_context
from core.adapters.month_inventory import recorded_months
from core.contracts.errors import CorrectionError


ADJUST_IN=';; >>> adjustments {month}'
ADJUST_OUT=';; <<< adjustments {month}'


def auto_block_span(root, month):
    """月文件里 auto-import 块的行号区间（1 基，开区间）；没有块返回 None。"""
    mf = operation_paths.month_file(root, month)
    if read_context.path_kind(mf) == 'missing':
        return None
    text = read_context.file_text(mf)
    key = blocks.AUTO_MARK_IN.format(month=month).split("（")[0]
    m = re.search(re.escape(key) + r"[^\n]*\n(.*?)"
                  + re.escape(blocks.AUTO_MARK_OUT.format(month=month)),
                  text, re.S)
    if m is None:
        return None
    start = text.count("\n", 0, m.start(1)) + 1
    end = text.count("\n", 0, m.end(1)) + 1
    return str(mf.resolve()), start, end


def posted_block_month(spans, meta):
    filename = meta.get('filename')
    line = meta.get('lineno')
    span = spans.get(str(read_context.resolved(filename))) if filename else None
    return span[0] if span and line is not None and span[1] <= line <= span[2] else None



def read_chunks(root, month):
    """手工区里的分录文本块列表（空行分段，逐块原样保留）。

    **文本级增删改**而不是「全解析再全渲染」：没被动的那些笔一个字节都不
    重排。自动生成的东西可以整块重写，人写下的东西不行——同一份文件里
    这两条纪律并存。
    """
    mf = operation_paths.month_file(root, month)
    if read_context.path_kind(mf) == 'missing':
        return []
    return manual_chunks(read_context.file_text(mf),month)


def manual_chunks(text, month):
    body = _block_body(text, month)
    if not body:
        return []
    return [c.strip("\n") for c in re.split(r"\n\s*\n", body.strip("\n")) if c.strip()]


@read_context.cached('manual-index',copy=True)
def manual_index(root):
    """`{manual_id: {"month","chunk","txn","idx"}}`，扫全部已知月份。

    手动分录不进 main.bean 之外的任何索引，所以「这个 id 在哪个月」只能扫。
    月份数是个位到两位数、每个月文件几十 KB，够快；换成把月份编进 id 会让
    「改日期跨月」变成换 id，稳定 id 就不稳定了。
    """
    out = {}
    for m in sorted(recorded_months(root)):
        for i, chunk in enumerate(read_chunks(root, m)):
            mid = _chunk_id(chunk)
            if not mid:
                continue
            txn = _parse_chunk(chunk)
            if txn is None:
                continue
            out[mid] = {"month": m, "idx": i, "chunk": chunk, "txn": txn}
    return out


def read_adjustments(root,month):
    from core.journal.core import data
    from core.journal.parser import parser

    path=operation_paths.month_file(root,month)
    if not path.exists():return []
    text=read_context.file_text(path);start=ADJUST_IN.format(month=month);end=ADJUST_OUT.format(month=month)
    if start not in text and end not in text:return []
    if text.count(start)!=1 or text.count(end)!=1:
        raise CorrectionError('调整凭证区段不完整，请保留账本后核查',code='adjustment_block_broken',status=409)
    body=text.split(start,1)[1].split(end,1)[0]
    txns,errors,_=parser.parse_string(body)
    if errors:raise CorrectionError('调整凭证无法读取',code='adjustment_block_broken',status=409)
    return [t for t in txns if isinstance(t,data.Transaction)]


def read_non_imported(root, month):
    """Observe transactions outside the automatic posting block."""
    from core.journal.core import data
    from core.journal.parser import parser
    path=operation_paths.month_file(root,month)
    if not path.is_file():return [], []
    parsed,errors,_=parser.parse_file(str(path))
    if errors:return [], errors
    span=auto_block_span(root,month)
    return [t for t in parsed if isinstance(t,data.Transaction) and str(t.date)[:7]==month
            and not (span and span[1]<=(t.meta or {}).get('lineno',-1)<=span[2])], []
