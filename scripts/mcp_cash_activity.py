""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from mcp_reports import _DATE, _PAGING, _page, _pick, _schema


_PAGE_SIZE = 200  # The daily-view API's maximum transaction page size.
_CENT = Decimal("0.01")


def _decimal(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("实际收付分量缺少有效金额。") from None
    if not number.is_finite():
        raise ValueError("实际收付分量缺少有效金额。")
    return number


def _money(value):
    return format(value.quantize(_CENT), "f")


def _categories(flow, direction):
    field = "spend_cats" if direction == "expense" else "income_cats"
    groups = []
    for row in flow[field]:
        children = None
        if isinstance(row.get("children"), list):
            ordered = sorted(row["children"], key=lambda c: _decimal(c["v"]), reverse=True)
            children = [{"name": child["name"], "amount_cny": child["v"]} for child in ordered]
        groups.append({"name": row["name"], "amount_cny": row["v"], "children": children})
    return groups


def _transaction_page(data, page, revision, period, currency, total=None):
    part = data.get("transactions") or {}
    source = data.get("source") or {}
    if (source.get("kind") != "current_ledger" or not revision or source.get("revision") != revision
            or part.get("source_revision") != revision or data.get("period") != period):
        raise ValueError("收付期间或账本版本已变化，请从第一页重新查询。")
    if (not currency or data.get("currency") != currency or data.get("flow", {}).get("basis") != "actual_cash"
            or part.get("date_range") != {"from": period["from"], "to": period["to"]}):
        raise ValueError("未取得同期间、同本位币的实际收付明细。")
    size, count = part.get("size"), part.get("total")
    if (type(size) is not int or size != _PAGE_SIZE or type(count) is not int or count < 0
            or total is not None and count != total or part.get("page") != page
            or part.get("pages") != max(1, (count + size - 1) // size)
            or not isinstance(part.get("rows"), list)
            or len(part["rows"]) != min(size, max(0, count - (page - 1) * size))):
        raise ValueError("实际收付明细页不完整，请重新查询。")
    return part


def _cash_legs(row, direction):
    """A transaction can contribute to both sides, or just the fee on a transfer."""
    movements = row.get("cash_movements")
    if not isinstance(movements, list):
        return None
    included = []
    for leg in movements:
        if not isinstance(leg, dict) or leg.get("amount") is None:
            return None
        native = _decimal(leg["amount"])
        if not native or (native < 0) != (direction == "expense"):
            continue
        if not leg.get("category") or not leg.get("currency") or leg.get("amount_cny_raw") is None:
            return None
        converted = _decimal(leg["amount_cny_raw"])
        if not converted or (native < 0) != (converted < 0):
            return None
        included.append((leg, abs(native), abs(converted)))
    # The daily-view filtered these rows by the *unrounded* side total.
    return included or None


def _transaction(row, legs, total):
    from mcp_journal import journal_key, scoped_voucher_ref, stable_entry_id

    month = row["ym"]
    raw_ref = row.get("voucher_ref")
    ref = scoped_voucher_ref(raw_ref, month, None)
    legacy_id = stable_entry_id(row.get("id"))
    ref_id = stable_entry_id(ref.get("entry_id")) if ref is not None else None
    compatible = row["date"][:7] == month and (raw_ref is None or ref is not None)
    if legacy_id and ref_id and legacy_id != ref_id:
        compatible = False
    entry_id = (ref_id or legacy_id) if compatible else None
    key = journal_key(ref) if compatible else None
    identity = None
    if key:
        identity = {"month": month, "source": "live", "voucher_key": key}
    elif entry_id:
        identity = {"month": month, "source": "live", "entry_id": entry_id}
    return {"date": row["date"], "month": month, "entry_id": entry_id, "entry_source": row.get("source"),
            "journal_ref": identity, "payee": row.get("payee"), "description": row.get("display_narration")
            or row.get("narration"), "amount_cny": _money(total),
            "cash_movements": [_pick(leg, "category", "account", "account_cn", "currency",
                                     "amount", "amount_cny", "amount_cny_raw") for leg in legs],
            "has_unresolved_cash": row.get("cash_unresolved", False),
            "unresolved_cash_amounts": [_pick(leg, "currency", "amount")
                                        for leg in row.get("cash_unresolved_amounts", [])]}


def get_cash_breakdown(api, direction, date_from=None, date_to=None, category=None,
                       offset=0, limit=10, revision=None):
    _page(offset, limit)
    if direction not in ("income", "expense"):
        raise ValueError("请选择收入 income 或支出 expense。")
    if (date_from is None) != (date_to is None):
        raise ValueError("起止日期须成对提供。")
    if offset and not revision:
        raise ValueError("继续分页请带上上一页的 source.revision。")
    query = {"basis": "actual_cash", "kind": "inc" if direction == "income" else "exp",
             "include_transactions": "1", "size": _PAGE_SIZE}
    if date_from is not None:
        query.update(date_from=date_from, date_to=date_to)
    first = api.get("/api/daily-view", page=1, **query)
    period, source, flow = first["period"], first["source"], first["flow"]
    stamp = source.get("revision")
    if revision is not None and stamp != revision:
        raise ValueError("收付期间或账本版本已变化，请从第一页重新查询。")
    if date_from is not None and (period["from"], period["to"]) != (date_from, date_to):
        raise ValueError("账本返回的日期范围与指定期间不一致。")
    currency = first.get("currency")
    first_page = _transaction_page(first, 1, stamp, period, currency)
    groups = _categories(flow, direction)
    selected_total = flow[direction]
    if category is not None:
        groups = [g for g in groups if g["name"] == category]
        if not groups:
            raise ValueError("本期没有这个方向的指定大类，请先省略 category 查询分类名称。")
        selected_total = groups[0]["amount_cny"]

    ranked = []
    missing = 0
    all_cny = Decimal(0)
    all_native, selected_native = defaultdict(Decimal), defaultdict(Decimal)
    for page in range(1, first_page["pages"] + 1):
        part = first_page if page == 1 else _transaction_page(
            api.get("/api/daily-view", page=page, **query), page, stamp, period, currency, first_page["total"])
        for row in part["rows"]:
            legs = _cash_legs(row, direction)
            if legs is None:
                missing += 1
                continue
            total = Decimal(0)
            chosen = []
            for leg, native, converted in legs:
                all_native[leg["currency"]] += native
                all_cny += converted
                if category is None or leg["category"] == category:
                    selected_native[leg["currency"]] += native
                    total += converted
                    chosen.append(leg)
            if chosen:
                ranked.append((total, _transaction(row, chosen, total)))

    # Rank unrounded contributions; individually displayed amounts and category
    # children can differ from a rounded headline by one or more cents.
    ranked.sort(key=lambda item: item[0], reverse=True)
    known = sum((amount for amount, _ in ranked), Decimal(0))
    expected_native = {ccy: _decimal(values[direction]) for ccy, values in flow["by_currency"].items()
                       if _decimal(values[direction])}
    period_exact = (flow.get("exact_cny") or {}).get(direction)
    period_matches = all_cny == _decimal(period_exact) if period_exact is not None else round(all_cny, 2) == _decimal(flow[direction])
    details_match = not missing and all_native == expected_native and period_matches and round(known, 2) == _decimal(selected_total)
    display_rounding = round(known, 2) - sum((round(amount, 2) for amount, _ in ranked), Decimal(0))
    if category is None:
        amounts = expected_native
    elif details_match:
        amounts = selected_native
    else:
        amounts = None
    native = None if amounts is None else {ccy: format(n, "f") for ccy, n in sorted(amounts.items())}

    end = offset + limit
    return {"book": api.book_label, "basis": "actual_cash", "direction": direction, "currency": currency,
            "period": _pick(period, "from", "to", "today", "empty", "has_activity"), "source": _pick(source, "kind", "revision"),
            "category": category, "period_total_cny": flow[direction], "selected_total_cny": selected_total,
            "by_currency": native, "categories": groups,
            "actual_cash_complete": flow["actual_cash_complete"],
            "unresolved_transactions": flow["reconciliation"]["unresolved_transactions"],
            "detail_complete": details_match,
            "detail_total_cny": _money(known), "transaction_display_rounding_cny": _money(display_rounding),
            "missing_detail_rows": missing,
            "total_transactions": len(ranked), "offset": offset, "next_offset": end if end < len(ranked) else None,
            "transactions": [row for _, row in ranked[offset:end]]}


TOOLS = [
    ("get_cash_breakdown",
     "查询实际实付或实收的大类、已披露的子类和交易金额排名。children 中可包含登记的资产名；"
     "逐笔只列指定方向和大类的真实资金分量，原币带方向。缺少子类为 null，明细不完整时排名仅含可核实部分。"
     "查看某笔完整凭证时，将非空 journal_ref 原样作为 get_journal 的参数，包括 source 和 voucher_key 或 entry_id。"
     "entry_id 为空时仍可使用 journal_ref 中的 voucher_key。"
     "续页沿用原查询并传 source.revision。日期省略时以账本默认期间为准。",
     _schema({"direction": {"type": "string", "enum": ["expense", "income"]}, "date_from": _DATE, "date_to": _DATE,
              "category": {"type": "string", "minLength": 1, "maxLength": 180},
              "revision": {"type": "string", "minLength": 1, "maxLength": 128}, **_PAGING}, ("direction",)),
     "read", get_cash_breakdown),
]
