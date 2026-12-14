"""Read the ledger's account declarations, independently of account workflows."""
from hashlib import sha256
import re

from core.adapters.account_declaration_file import read_declaration_text, read_declarations
from core.contracts.account_declaration_rows import account_rows, directory_names

from core.contracts.booking_markers import MARK_ACCOUNTS_IN, MARK_ACCOUNTS_OUT

_OPEN_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\s+open\s+(\S+)", re.M)
_CLOSE_RE = re.compile(r"^([0-9]{4}-[0-9]{2}-[0-9]{2})\s+close\s+(\S+)", re.M)


def list_accounts(root):
    """Return current and closed declarations from this ledger's account file."""
    return account_rows(read_declarations(root))


def cash_of(root):
    """Declared funding accounts using the balance sheet's cash classifications."""
    from core.domain.account_vocabulary import BS_CASH_L1

    return frozenset(r["account"] for r in list_accounts(root)
                     if str(r.get("cn_l1") or "").strip() in BS_CASH_L1)


def category_inputs(root):
    """Give category consumers the exact observed declaration and its revision."""
    observed = read_declarations(root)
    return (observed, sha256(observed[1]).hexdigest()[:16]) if observed is not None else (None, "")


def account_names(root):
    """Return the existing display names, including closed declarations."""
    return directory_names(read_declarations(root))


def _block_text(root, path=None, mark_in=MARK_ACCOUNTS_IN,
                mark_out=MARK_ACCOUNTS_OUT):
    """自动块内的正文；没有块返回空串。"""
    text = read_declaration_text(root, path)
    key = mark_in.split("（")[0]
    i = text.find(key)
    if i < 0:
        return ""
    j = text.find(mark_out, i)
    return text[i:j if j >= 0 else len(text)]


def block_accounts(root, path=None, mark_in=MARK_ACCOUNTS_IN,
                   mark_out=MARK_ACCOUNTS_OUT):
    """自动块**内**已声明的科目名。

    查重只能拿块**外**的手工科目比——块是整体替换的，块内那些正要被重写，
    算成冲突的话「同一批科目再存一次」就永远失败，幂等性无从谈起。
    """
    return set(_OPEN_RE.findall(_block_text(root, path, mark_in, mark_out)))


def block_closes(root, path=None, mark_in=MARK_ACCOUNTS_IN,
                 mark_out=MARK_ACCOUNTS_OUT):
    """自动块**内**的停用指令 `{科目: 停用日}`。

    块**外**的手工 close 不在此列：那是人自己写的，整块重写时不该被搬进来
    （搬进来 = 同一个科目两条 close，账本当场加载失败）。
    """
    return {a: d for d, a in _CLOSE_RE.findall(
        _block_text(root, path, mark_in, mark_out))}
