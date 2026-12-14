"""Identify month review matters from the same scope used by the report."""
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlencode

from core.contracts.legacy_hash import correction_digest


def issue_id(month, code, account, qualifier=None):
    return "mi-" + correction_digest((month, code, account, qualifier))[:32]


def presentation_code(group):
    return "maturity_unknown" if group == "长期借款" else "liquidity_unknown"


def _review_scopes(row):
    if row["scopes"]:
        return row["scopes"]
    scope = dict(kind="liquidity", amount=row["value"])
    if not row["whole"] or row["group"] == "长期借款":
        scope["remainder"] = True
    return [scope]


def _asset_questions(row, asset_accounts):
    account, name = row["account"], row["label"]
    for scope in _review_scopes(row):
        kind = scope["kind"]
        qualifier = scope.get("symbol") or scope.get("currency")
        if kind == "maturity" and sum(bool(v) for v in row["currencies"].values()) == 1:
            qualifier = None
        suffix = "其余余额" if scope.get("remainder") else qualifier
        account_suffix = account.rsplit(":", 1)[-1] if account in asset_accounts else None
        qualifiers = "，".join(filter(None, (account_suffix, suffix)))
        yield dict(
            account=account, object=f"{name}（{qualifiers}）" if qualifiers else name,
            code=presentation_code("长期借款" if kind == "maturity" else ""),
            amount=scope["amount"], currency=scope["currency"] if kind == "maturity" else "CNY",
            detail="需核实未来十二个月到期本金。" if kind == "maturity" else "需核实本期流动性分类。",
            input={**{key: value for key, value in scope.items() if key != "amount"}, "account": account},
            qualifier=qualifier, row_ids=[row["row_id"]],
        )


def _unknown_valuation_members(row):
    members = [item for item in row["valuation"] if item["classification"] == "unknown" and item["value"]]
    if not members:
        return []
    # The report has already reconciled the pool. Preserve its unknown
    # subtotal when displaying individual asset questions in CNY cents.
    amounts = [item["value"].quantize(Decimal(".01"), rounding=ROUND_HALF_UP) for item in members]
    largest = max(range(len(members)), key=lambda i: abs(members[i]["value"]))
    amounts[largest] += row["value"] - sum(amounts)
    return [{**item, "value": amount} for item, amount in zip(members, amounts, strict=True)]


def presentation_matters(month, rows):
    """Attach adjustment amounts only to proven underlying holding questions."""
    matter_rows = []
    valuation_rows = [row for row in rows if "valuation" in row]
    asset_accounts = {base for row in valuation_rows for base in row["owners"]}
    by_account = {}
    for row in rows:
        if "valuation" in row:
            continue
        if row["account"] is None:
            matter_rows.append(dict(account=None, object=row["label"], code="account_classification",
                                    amount=row["value"], currency="CNY", detail="请核对账户科目在本月的列报归属。",
                                    action="核对账户", href="/app/accounts", qualifier=None, row_ids=[row["row_id"]]))
            continue
        questions = list(_asset_questions(row, asset_accounts))
        matter_rows.extend(questions)
        by_account.setdefault(row["account"], []).extend(questions)

    def whole(candidate):
        field = candidate["input"]
        return field["kind"] == "liquidity" and not (
            field.get("currency") or field.get("symbol") or field.get("remainder"))

    for row in valuation_rows:
        if not (members := _unknown_valuation_members(row)):
            whole_questions = [candidate for candidate in by_account.get(row.get("dedicated_owner"), ()) if whole(candidate)]
            if len(whole_questions) == 1:
                whole_questions[0]["amount"] += row["value"]
                whole_questions[0]["row_ids"].append(row["row_id"])
                continue
            labels = "、".join(row["owner_names"].values())
            if row["automatic"]:
                detail = "本月估值将在结账时更新，当前仍按账面已计提金额列示。"
                action = href = None
            else:
                detail = "本期调整金额缺少可核对的持仓归属，请查看该科目的原始分录和计量依据。"
                action = "核对调整余额与分录"
                href = "/app/books/account-balances?" + urlencode({"month": month, "account": row["account"]})
            matter_rows.append(dict(
                account=row["account"], object=labels or "投资估值", code="valuation_adjustment_basis",
                amount=row["value"], currency="CNY", qualifier=None, row_ids=[row["row_id"]],
                detail=detail, action=action, href=href, review_only=True,
                waiting_for_measurement=row["automatic"],
            ))
            continue
        for member in members:
            account, symbol = member["account"], member["symbol"]
            candidates = by_account.setdefault(account, [])
            question = next((candidate for candidate in candidates
                             if candidate["input"].get("symbol") == symbol or whole(candidate)), None)
            if question is None:
                name = row["owner_names"][account]
                question = dict(
                    account=account, object=f"{name}（{symbol}）", code="liquidity_unknown", amount=Decimal(0),
                    currency="CNY", detail="需核实该持仓的用途及变现计划。",
                    input=dict(kind="liquidity", account=account, symbol=symbol), qualifier=symbol, row_ids=[],
                )
                matter_rows.append(question)
                candidates.append(question)
            question["amount"] += member["value"]
            question["row_ids"].append(row["row_id"])

    for matter in matter_rows:
        ident = issue_id(month, matter["code"], matter["account"] or matter["object"], matter["qualifier"])
        yield {**matter, "id": ident}
