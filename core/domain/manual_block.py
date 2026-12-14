"""The exact grammar and in-memory transaction text of a manual block."""
import re


MANUAL_MARK_IN = ";; >>> manual {month}（手动记一笔，勿手改本块：改动经 /api/entries 指令）"
MANUAL_MARK_OUT = ";; <<< manual {month}"
META_ID = "manual_id"


def _marks(month):
    return MANUAL_MARK_IN.format(month=month), MANUAL_MARK_OUT.format(month=month)


def _block_body(text, month):
    """月文件文本里手工区的**块体**；没有该块返回 None。"""
    mark_in, mark_out = _marks(month)
    key = mark_in.split("（")[0]
    m = re.search(re.escape(key) + r"[^\n]*\n(.*?)" + re.escape(mark_out),
                  text, re.S)
    return None if m is None else m.group(1)


def _chunk_id(chunk):
    m = re.search(r'^\s*' + re.escape(META_ID) + r':\s*"([^"]+)"', chunk, re.M)
    return m.group(1) if m else None


def _parse_chunk(chunk):
    from core.journal.core.data import Transaction
    from core.journal.parser import parser

    entries, _, _ = parser.parse_string(chunk + "\n")
    txns = [e for e in entries if isinstance(e, Transaction)]
    return txns[0] if txns else None
