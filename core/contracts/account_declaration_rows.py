"""Parse declaration bytes into account rows and display names."""
from core import account_dates

COUNTERPARTY_FIELDS = ("counterparty_unified", "counterparty_name", "counterparty_primary", "counterparty_detail", "counterparty_link_explicit")
USER_ACCOUNT_FIELDS = (*COUNTERPARTY_FIELDS, "account_product")
MEASUREMENT_FIELDS = ("measured_position", "measurement_currency", "measurement_from")
DIRECTORY_FIELDS = ("technical", *MEASUREMENT_FIELDS)


def parse_declarations(observed):
    from io import BytesIO

    if observed is None:
        return []
    path, data = observed
    from core.journal.parser import parser

    entries, _, _ = parser.parse_file(BytesIO(data), report_filename=str(path))
    return entries


def account_rows(observed):
    """账本里全部 open 科目（含已 close 的，标出来）。

    `queue_api.accounts()` 只取 Expenses/Income——那是审核队列选科目用的
    白名单。建账要看全部五个根，还要币种与开户日，故另取一份。
    """
    entries = parse_declarations(observed)
    if not entries:
        return []
    from core.journal.core.data import Close, Open

    closed = {e.account: e.date for e in entries if isinstance(e, Close)}
    out = []
    for e in entries:
        if not isinstance(e, Open):
            continue
        meta = e.meta or {}
        out.append({
            "account": e.account,
            "root": e.account.split(":")[0],
            "currencies": list(e.currencies or []),
            "cn_l1": meta.get("cn_l1") or "",
            "cn_l2": meta.get("cn_l2") or "",
            "date": e.date.isoformat(),
            **{key: str(meta[key]) if key == "measurement_from" else meta[key]
               for key in (*USER_ACCOUNT_FIELDS, *DIRECTORY_FIELDS) if key in meta},
            **({'technical_open':True} if account_dates.is_technical(e.date,meta) else {}),
            "closed": e.account in closed,
            "closed_date": closed.get(e.account).isoformat()
            if e.account in closed else None,
        })
    return sorted(out, key=lambda r: r["account"])



def directory_names(observed):
    """{科目: 中文名}，用于富化展示。含已 close 与待分类（只读展示要认得出）。"""
    entries = parse_declarations(observed)
    if not entries:
        return {}
    from core.journal.core.data import Open

    out = {}
    for e in entries:
        if isinstance(e, Open):
            meta = e.meta or {}
            l1 = meta.get("cn_l1") or ""
            out[e.account] = meta.get("cn_l2") or l1 or e.account
    return out
