"""Month journal and full vouchers, always from one explicitly selected report."""
from datetime import date, timedelta
from hashlib import sha256
import json
import re

import mcp_reports as reports


class JournalChanged(ValueError):
    code = "source_changed"


# Journal amounts are in posting units. The optional raw strings retain precision.
_FIELDS = ("voucher", "line", "date", "channel", "payee", "payee_full", "narration", "narration_full",
           "cat", "l1", "l2", "acct", "ccy", "dr", "cr", "dr_raw", "cr_raw", "tags", "entry_id", "reversal_pair")


def journal_key(ref):
    """Opaque read-only identity shared with the cash activity query."""
    if not isinstance(ref, dict):
        return None
    locator = ref.get("locator")
    if (not isinstance(locator, str) or not 0 < len(locator) <= 16384 or not locator.strip()
            or ref.get("stage", "posted") != "posted"):
        return None
    return sha256(locator.encode("utf-8")).hexdigest()


def scoped_voucher_ref(ref, month, archive):
    if (isinstance(ref, dict) and ref.get("month") == month and ref.get("archive") == archive
            and ref.get("stage", "posted") == "posted"):
        return ref
    return None


def stable_entry_id(value):
    return value if isinstance(value, str) and value.strip() and len(value) <= 2048 else None


def _selected_key(row, month, archive):
    return journal_key(scoped_voucher_ref(row.get("voucher_ref"), month, archive))


def _entry_ids(row, month, archive):
    ref = scoped_voucher_ref(row.get("voucher_ref"), month, archive) or {}
    return {ident for value in (row.get("entry_id"), ref.get("entry_id")) if (ident := stable_entry_id(value))}


def _row(row, context):
    result = reports._pick(row, *_FIELDS)
    archive = None if context["source"] == "live" else context["source"]
    ids = _entry_ids(row, context["month"], archive)
    if len(ids) == 1:
        result["entry_id"], = ids
    elif len(ids) > 1:
        result.pop("entry_id", None)
    key = _selected_key(row, context["month"], archive)
    if key:
        result["voucher_key"] = key
    return result


def _period_day(value, month):
    if value is None:
        return
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("请使用 YYYY-MM-DD 指定序时账日期。") from None
    if parsed.isoformat() != value or value[:7] != month:
        raise ValueError("筛选日期必须在所选月份内。")


def _nonempty(value, name):
    if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 2048):
        raise ValueError(f"{name}应为非空文本，最多 2048 个字符。")


def _read(api, month, source):
    if source == "auto":
        formal = api.formal_archive(month)
        source = "live" if formal is None else formal
    resolved, query = reports._select(api, month, source)
    doc = api.get("/api/statements", **query)
    archive = query.get("asof")
    if (doc.get("month") != month or doc.get("archive") != archive or
            bool(doc.get("as_issued")) != (archive is not None)):
        raise JournalChanged("序时账来源或月份发生变化，请重新读取。")
    rows = doc.get("journal")
    if not isinstance(rows, list):
        raise ValueError("该版报表未提供月度序时账。")
    cutoff = doc.get("cutoff")
    # Preserve the original order. Both display coordinates and the proof behind a
    # voucher can change even if the month and the number of postings stay the same.
    basis = [str(api.root), getattr(api, "identity", None), month, resolved, cutoff, rows]
    encoded = json.dumps(basis, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    source_info = dict(book=api.book_label, month=month, source=resolved, revision=sha256(encoded).hexdigest())
    if cutoff:
        source_info["as_of"] = (date.fromisoformat(cutoff) - timedelta(days=1)).isoformat()
    return rows, source_info


def _matches(row, date_from, date_to, account, query):
    if date_from and row["date"] < date_from or date_to and row["date"] > date_to:
        return False
    if account and not (row["acct"] == account or row["acct"].startswith(account + ":")
                        or account in (row.get("cat"), row.get("l1"), row.get("l2"))):
        return False
    if query:
        for key in ("narration", "payee"):
            full = row.get(key + "_full")
            text = full if full is not None else row.get(key, "")
            if query in text.casefold():
                return True
        return False
    return True


def _terms(api, raw_rows, output_rows, month, source):
    """Add cost and transaction price only from the exact selected voucher evidence."""
    archive = None if source == "live" else source
    ref = scoped_voucher_ref(raw_rows[0].get("voucher_ref"), month, archive)
    if not ref or not journal_key(ref) or not ref.get("content_revision"):
        return "unavailable"
    if any(r.get("voucher_ref") != ref for r in raw_rows):
        raise JournalChanged("同一凭证的分录来源不一致，请重新读取。")
    try:
        detail = api.get("/api/vouchers", locator=ref["locator"])
    except ValueError as exc:
        # An older issue can retain its full journal but lack a resolvable voucher proof.
        if archive and getattr(exc, "code", None) in {"voucher_stale", "voucher_proof_unavailable"}:
            return "unavailable"
        raise
    issued = detail.get("as_issued")
    if detail.get("voucher_ref") != ref or (issued is not None and not archive) or (
            archive and (not issued or (issued.get("month"), issued.get("archive")) != (month, archive))):
        raise JournalChanged("凭证与序时账版本不一致，请重新读取。")
    postings = {p["line"]: p for p in detail["postings"]}
    if (len(postings) != len(detail["postings"]) or len(postings) != len(raw_rows)
            or postings.keys() != {r["line"] for r in raw_rows}):
        raise JournalChanged("凭证分录与该版序时账不一致，请重新读取。")
    for row in output_rows:
        p = postings.get(row["line"])
        if p is None or (p["account"], p["unit"]) != (row["acct"], row["ccy"]):
            raise JournalChanged("凭证分录与该版序时账不一致，请重新读取。")
        row.update(reports._pick(p, "cost", "price"))
    return "available"


def _voucher(api, rows, context, voucher, entry_id, voucher_key):
    if entry_id is not None or voucher_key is not None:
        archive = None if context["source"] == "live" else context["source"]
        if voucher_key is not None:
            keys = [_selected_key(row, context["month"], archive) for row in rows]
            identities = [{key} if key is not None else set() for key in keys]
            expected = voucher_key
            incomplete = any(key is None for key in keys)
        else:
            identities = [_entry_ids(row, context["month"], archive) for row in rows]
            expected = entry_id
            incomplete = any(not ids and "entry_id" not in row for row, ids in zip(rows, identities))
        numbers = {row["voucher"] for row, ids in zip(rows, identities) if expected in ids}
        if not numbers:
            return {**context, "mode": "voucher", "status": "identity_unavailable" if incomplete else "not_found",
                    "total": 0, "rows": []}
        if len(numbers) != 1:
            return {**context, "mode": "voucher", "status": "ambiguous", "rows": [],
                    "vouchers": sorted(numbers)}
        voucher, = numbers
        if any(ids != {expected} for row, ids in zip(rows, identities) if row["voucher"] == voucher):
            raise JournalChanged("凭证的分录身份不一致，无法按该编号定位。")
    selected = [r for r in rows if r["voucher"] == voucher]
    if not selected:
        return {**context, "mode": "voucher", "status": "not_found", "total": 0, "rows": []}
    output = [_row(r, context) for r in selected]
    terms = _terms(api, selected, output, context["month"], context["source"])
    return {**context, "mode": "voucher", "status": "available", "voucher": voucher,
            "terms_status": terms, "total": len(output), "rows": output}


def get_journal(api, month, source="auto", date_from=None, date_to=None, account=None, q=None,
                offset=0, limit=50, revision=None, voucher=None, entry_id=None, voucher_key=None):
    reports._check_month(month)
    reports._page(offset, limit)
    _period_day(date_from, month)
    _period_day(date_to, month)
    if date_from and date_to and date_from > date_to:
        raise ValueError("序时账起始日期不能晚于结束日期。")
    for value, name in ((q, "关键词"), (account, "科目"), (entry_id, "分录编号")):
        _nonempty(value, name)
    if voucher is not None and (not isinstance(voucher, str)
                               or not re.fullmatch(month.replace("-", "") + "-[0-9]{4,}", voucher)):
        raise ValueError("请使用所选期间序时账中的完整凭证号。")
    if voucher_key is not None and (not isinstance(voucher_key, str) or not re.fullmatch("[0-9a-f]{64}", voucher_key)):
        raise ValueError("请使用查询返回的凭证标识 voucher_key。")
    selectors = (voucher, entry_id, voucher_key)
    if sum(value is not None for value in selectors) > 1:
        raise ValueError("请用凭证号、分录编号或凭证标识中的一种查询整张凭证。")
    whole = any(value is not None for value in selectors)
    if whole and (offset or any(v is not None for v in (date_from, date_to, account, q))):
        raise ValueError("整张凭证直接按编号读取，请移除分页位置和其他筛选条件。")
    if offset and not revision:
        raise ValueError("翻页请原样使用上一页的 next_page，以固定月份、来源及版本。")
    if revision is not None and (not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{64}", revision)):
        raise ValueError("请使用本工具返回的版本标识。")
    rows, context = _read(api, month, source)
    if revision is not None and context["revision"] != revision:
        raise JournalChanged("该月序时账已有变化，请从第一页重新读取。")
    if whole:
        return _voucher(api, rows, context, voucher, entry_id, voucher_key)
    filters = {k: v for k, v in {"date_from": date_from, "date_to": date_to, "account": account, "q": q}.items()
               if v is not None}
    query = q.casefold() if q else None
    matches = [r for r in rows if _matches(r, date_from, date_to, account, query)]
    page = reports._window(matches, offset, limit)
    next_page = None
    if page["next_offset"] is not None:
        next_page = {**reports._pick(context, "month", "source", "revision"), **filters,
                     "limit": limit, "offset": page["next_offset"]}
    return {**context, "mode": "postings", "status": "available" if matches else ("no_matches" if rows else "empty"),
            "filters": filters, **page, "rows": [_row(r, context) for r in page["rows"]],
            "next_page": next_page}


_DATE = {"type": "string", "format": "date"}
_SOURCE = {"type": "string", "pattern": "^(auto|formal|live|v[0-9]+)$", "default": "auto",
           "description": "auto 使用当月正式版，无正式版时使用实时数据。formal 只查询正式版。"}
TOOLS = [
    ("get_journal",
     "按月查询序时账，默认优先正式版，未正式发行则查实时账。支持日期、科目、大类和摘要关键词筛选。金额的单位为 ccy（可为资产数量）；"
     "dr/cr 分别为借贷，dr_raw/cr_raw 若存在则为原精度。查看收付逐笔的凭证时，将非空 journal_ref 原样作为本工具参数，包括 source；"
     "entry_id 为空时仍可通过其中的 voucher_key 查看。序时账翻页原样使用 next_page，追问已有序时账时沿用 "
     "month/source/revision 并指定 voucher、entry_id 或 voucher_key，读取整张凭证及已核实的成本、价格。",
     reports._schema({"month": reports._MONTH_FIELD, "source": _SOURCE, "date_from": _DATE, "date_to": _DATE,
                      "account": {**reports._TEXT, "description": "完整科目、上级科目或准确的中文分类名。"},
                      "q": {**reports._TEXT, "description": "在摘要和对方中搜索，可匹配部分文字。"},
                      "voucher": {**reports._TEXT, "description": "本期凭证号，如 202607-0001。"},
                      "entry_id": {**reports._TEXT, "description": "同月同版的稳定分录编号。收付逐笔追问请优先原样使用 journal_ref。"},
                      "voucher_key": {"type": "string", "pattern": "^[0-9a-f]{64}$",
                                      "description": "限定同月同版的凭证标识，可从收付逐笔或序时账取得。"},
                      "revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, **reports._PAGING},
                     ("month",)), "read", get_journal)]
