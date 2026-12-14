"""Things requiring attention before issue, using the same facts as the statements."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from core import notes, report_views
from core.currency_coverage import missing_fixings_through
from core.contracts.errors import CorrectionError, ViewError, IncompleteReporting
from core.contracts.legacy_hash import correction_digest
from core.contracts.period import correction_month
from core.contracts.period import month_last_day
from core.domain import reporting_basis
from core.domain.accounting_policy import base_of
from core.domain.month_review_items import issue_id, presentation_matters
from core.domain.market_prices import unmapped_positions


REPORTING_FACT = "reporting_fact"


def collect(root, month, *, queries, include_candidate=True):
    issued = bool(queries.month_reads.has_issued(root, month))
    archive = queries.month_reads.formal_archive(root, month) if issued else None
    entries = [] if archive else queries.load(root).entries
    items = []
    day = month_last_day(month)
    def add(code, obj, amount, currency, detail, action=None, href=None, severity="review", field=None, account=None):
        row = dict(code=code, object=obj, amount=str(amount) if amount is not None else None,
                   currency=currency, detail=detail, action=action, href=href, severity=severity)
        row["month"] = month
        row["id"] = issue_id(month, code, account or obj,
                             currency if code == "cash_negative" else obj if code == "position_measurement" else None)
        if field is not None and (not issued or archive):
            row["input"] = dict(**field, as_of=day.isoformat())
            row["action_mode"] = "correction" if archive else "save"
            row["action"] = "预览列报更正" if archive else "填写列报依据"
        if account is not None:
            row["account"] = account
        items.append(row)

    def positions(where, current):
        if issued:
            document = queries.report_files.policy_files.optional_projection(where) or {}
            for account, symbol in unmapped_positions(current, document, day):
                add("position_measurement", symbol, None, None, "持仓未纳入本期投资计量。",
                    severity="review", account=account)
            return
        from core.application.broker_holdings import position_reviews

        for position in position_reviews(where, month, current, queries=queries):
            confirmation = position.get("confirmation")
            detail = position.get("detail") or ("本月结单与已入账持仓一致，可采用结单的报价币计量。" if confirmation
                                               else "缺少能对应本持仓的原成交、期末数量或价格，请核对该账户的结单与入账。")
            add("position_measurement", position["symbol"], None, None, detail,
                None if confirmation else position.get("action"), None if confirmation else position.get("href"),
                "blocking", account=position["account"])
            items[-1]["position_measurement"] = {"account": position["account"], "label": position.get("label"),
                                                  "confirmation": confirmation}
            if "recovery" in position:
                items[-1]["position_measurement"]["recovery"] = position["recovery"]

    def add_currency_issue(code, use, detail, archive=None):
        fixing = use['fetch']
        obj = f"{fixing['date']} {use['currency']} 折算" if fixing else f"{use['currency']} 折算"
        add('report_currency_basis', obj, None, None, detail,
            severity='blocking' if not issued and code != 'missing_exchange_rate' else 'review')
        items[-1]['reporting_issue'] = dict(month=month, archive=archive, code=code, use=use)

    def historical_fixings(excluded=()):
        if issued:
            return
        configured = queries.report_files.policy_files.currencies(root)
        document = queries.report_files.policy_files.optional_projection(root) or {}
        base = base_of(configured)
        cutoff = min(day, date.today()) + timedelta(days=1)
        for fixing, codes in missing_fixings_through(entries, configured, cutoff, document).items():
            fx_month = fixing[:7]
            repairable = not queries.month_reads.has_issued(root, fx_month)
            for currency in codes:
                if (currency, fixing) in excluded:
                    continue
                use = dict(currency=currency, first_used=fx_month + '-01', accounts=[], roles=[],
                           fetch=dict(month=fx_month, date=fixing, quote_currency=base) if repairable else None)
                if not repairable:
                    use['fetch_blocked'] = 'issued'
                add_currency_issue('missing_exchange_rate', use,
                                   f"缺少 {fixing} 的 {currency} 兑 {base} 月末汇率。")

    if not archive:
        positions(root, entries)
    try:
        source = report_views.source(root, month, entries, archive=archive, queries=queries, presentation_only=True)
    except IncompleteReporting as exc:
        offered = set()
        for issue in exc.issues:
            for use in issue['uses']:
                add_currency_issue(issue['code'], use, issue['message'], archive=exc.archive)
                if use['fetch']:
                    offered.add((use['currency'], use['fetch']['date']))
        historical_fixings(offered)
        return dict(month=month, items=items)
    except ViewError as exc:
        if exc.status != 404:
            raise
        return dict(month=month, items=items)
    if archive:
        entries = source.entries
        positions(source.root, entries)
    historical_fixings()
    for event in notes.cash_events(month, entries, ccys=source.currencies):
        if event["asserted"]:
            detail = "账面期末余额为负，请核对交收与余额依据。"
        else:
            detail = "账面期末余额为负，缺少独立期末余额依据。请核对资金来源与交收。"
        add("cash_negative", event["display"], event["amount"], event["ccy"], detail,
            "核对资金来源", f"/app/month/{month}?step=2#rv-balances", account=event["account"])
    items.extend(_presentation_items(source, issued=issued))
    if archive and include_candidate and any(row.get("input") for row in items):
        from core.correction_legacy import legacy_pending, source_update
        pending = next((v for v in legacy_pending(root,[month],queries=queries) if source_update(v)), None)
        if pending:
            for row in items:
                if row.get("action_mode") == "correction":
                    row["include_source_update"] = True
        _attach_candidates(root, archive, items, queries=queries, pending=pending)
    return dict(month=month, items=items)


def pending_presentation(root, month, *, queries, entries=None, strict=False):
    """Checks for a first issue and its work area share the report's classification."""
    try:
        if entries is None:
            entries = queries.load(root).entries
        source = report_views.source(root, month, entries, queries=queries, presentation_only=True)
    except AssertionError:
        if strict:
            raise
        # Bad ledger inputs have their own final validation and the navigation
        # read must remain available to reach the pages used to fix them.
        return []
    except IncompleteReporting:
        if strict:
            raise
        return []
    except ViewError as exc:
        if exc.status != 404:
            raise
        return []
    return [item for item in _presentation_items(source, issued=False) if item["severity"] == "blocking"]


def _presentation_items(source, *, issued):
    month, day = source.month, month_last_day(source.month)
    unknown = []
    report_views.month_rows(source, unresolved_presentation=unknown, balance_only=True)
    items = []
    for matter in presentation_matters(month, unknown, base_of(source.currencies)):
        item = {key: matter[key] for key in ("id", "code", "object", "currency", "detail")}
        if matter["account"] is not None:
            item["account"] = matter["account"]
        item.update(month=month, amount=str(matter["amount"]), action=matter.get("action"), href=matter.get("href"),
                    severity="review" if issued or matter.get("review_only") else "blocking")
        if issued and matter.get("waiting_for_measurement"):
            item["detail"] = "冻结的持仓和行情不足以逐项核对调整金额，报表保留发行金额。"
        if matter.get("input") and (not issued or source.archive):
            item.update(input=dict(**matter["input"], as_of=day.isoformat()),
                        action_mode="correction" if source.archive else "save",
                        action="预览列报更正" if source.archive else "填写列报依据")
        items.append(item)
    return items


def _attach_candidates(root, archive, items, *, queries, pending=None):
    candidates = {}
    for draft in sorted(queries.correction_facts.owned_corrections(root),
                        key=lambda row: row.get("updated_at", ""), reverse=True):
        if draft["state"] in ("completed", "cancelled"):
            continue
        adopted = (draft.get("_legacy") or {}).get("changes", [])
        if (pending and adopted != [pending]) or (not pending and adopted):
            continue
        for op in draft["operations"]:
            if (op["type"] == REPORTING_FACT
                    and (op.get("_reporting_basis") or {}).get("archive") == archive):
                candidates.setdefault(op["issue_id"], {k: draft[k] for k in ("id", "revision", "state")})
    for row in items:
        if row["id"] in candidates:
            row["candidate"] = candidates[row["id"]]


def _prepare(root, month, body, *, queries, issued=False):
    if not isinstance(body, dict):
        raise ViewError("请提供本期列报依据。")
    source = body.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 500:
        raise ViewError("请填写简短的判断依据。", "source")
    rows = collect(root, month, queries=queries, include_candidate=False)["items"]
    target = next((row for row in rows if row.get("input") and
                   all(body.get(k) == v for k, v in row["input"].items()) and
                   (not issued and "issue_id" not in body or body.get("issue_id") == row.get("id"))), None)
    if target is None:
        raise ViewError("此项已有变化，请刷新后核对。", "account", 409)
    record = dict(account=body["account"], as_of=body["as_of"], source=source.strip(),
                  evidence_kind="user_statement", confirmed_at=date.today().isoformat())
    if body["kind"] == "liquidity":
        if body.get("classification") not in ("current", "noncurrent"):
            raise ViewError("请选择流动或非流动。", "classification")
        record["classification"] = body["classification"]
        for field in ("symbol", "currency", "remainder"):
            if field in target["input"]:
                record[field] = target["input"][field]
        if not issued:
            record["valid_from"] = record.pop("as_of")
        return "liquidity", record, target
    if body.get("no_principal_before") is not None:
        field = "no_principal_before"
        if issued or body.get("currency") != target["currency"] or body.get("current_principal") is not None:
            raise ViewError("请从两种本金依据中选择一项，并使用借款原币。", field)
        try:
            covers_window = reporting_basis.principal_free_window(record["as_of"], body[field])
        except ValueError as exc:
            raise ViewError("请填写有效的本金免还截止日期。", field) from exc
        if not covers_window:
            raise ViewError("免还期未覆盖未来十二个月，请按还款计划填写应还本金。", field)
        record.update(currency=target["currency"], valid_from=record.pop("as_of"),
                      no_principal_before=body[field])
        return "maturities", record, target
    try:
        amount = Decimal(str(body.get("current_principal")))
    except InvalidOperation:
        amount = Decimal("NaN")
    if (body.get("currency") != target["currency"] or not amount.is_finite() or
            not 0 <= amount <= Decimal(target["amount"])):
        raise ViewError("本金须以该借款原币填写，金额应在零与未偿本金之间。", "current_principal")
    record.update(currency=target["currency"], current_principal=str(amount))
    return "maturities", record, target


def _updated_facts(facts, key, record):
    time_key = "as_of" if "as_of" in record else "valid_from"
    def replaced(row):
        if reporting_basis.scope(row) != reporting_basis.scope(record):
            return False
        return str(row.get(time_key)) == record[time_key] or (
            time_key == "valid_from" and str(row.get("as_of")) == record[time_key]
            and row.get("classification") == "unknown")

    kept = [row for row in facts.get(key, []) if not replaced(row)]
    updated = {**facts, key: [*kept, record]}
    try:
        reporting_basis.validated(updated)
        reporting_basis.applicable(updated, key, record[time_key])
    except ValueError as exc:
        raise ViewError(str(exc), "account") from exc
    return updated


def prepare_operation(root, op, *, queries):
    month = correction_month(op.get("month"))
    allowed = {"type", "operation_id", "month", "issue_id", "kind", "account", "as_of", "source"}
    if op.get("kind") == "liquidity":
        allowed.update(("classification", "currency", "symbol", "remainder"))
    elif op.get("kind") == "maturity":
        allowed.update(("currency", "current_principal"))
    if set(op) - allowed:
        raise CorrectionError("这项操作包含不支持的列报依据。", "operations")
    archive = queries.month_reads.formal_archive(root, month)
    if not archive:
        raise CorrectionError("只有已正式发行的月份可以预览列报更正。", "month", "reporting_fact_unissued", 409)
    try:
        key, record, target = _prepare(root, month, op, queries=queries, issued=True)
        facts = queries.report_files.presentation_facts(root)
        _updated_facts(facts, key, record)
        previous = [row for row in reporting_basis.applicable(facts, key, record["as_of"])
                    if row["account"] == record["account"]]
    except (ViewError, ValueError) as exc:
        status = exc.status if isinstance(exc, ViewError) else 400
        field = exc.field if isinstance(exc, ViewError) else "account"
        raise CorrectionError(str(exc), field, "reporting_fact_stale" if status == 409 else "invalid_reporting_fact",
                              status) from exc
    basis = dict(archive=archive, issue_id=target["id"], live_evidence=correction_digest(previous))
    if key == "maturities":
        basis.update(amount=target["amount"], currency=target["currency"])
    return {**op, "source": record["source"], "_reporting_basis": basis,
            "_reporting_key": key, "_reporting_record": record,
            "_summary": f"补充{target['object']}列报依据"}


def verify_operation(root, op, *, queries):
    checked = prepare_operation(root, {k: v for k, v in op.items() if not k.startswith("_")}, queries=queries)
    if (checked["_reporting_basis"] != op.get("_reporting_basis")
            or checked["_reporting_key"] != op.get("_reporting_key")
            or {k: v for k, v in checked["_reporting_record"].items() if k != "confirmed_at"}
            != {k: v for k, v in (op.get("_reporting_record") or {}).items() if k != "confirmed_at"}):
        raise CorrectionError("该列报事项的发行版本或凭证依据已有变化，请重新建立草稿。",
                              "month", "reporting_fact_stale", 409)


def apply_candidate(root, op, *, queries, save_facts):
    try:
        facts = queries.report_files.presentation_facts(root)
        document = _updated_facts(facts, op["_reporting_key"], op["_reporting_record"])
    except ViewError as exc:
        raise CorrectionError(str(exc), exc.field, "invalid_reporting_fact", exc.status) from exc
    save_facts(root, document)
    queries.invalidate(root)


def revise_frozen_facts(facts, operations):
    for op in operations:
        facts = _updated_facts(facts, op["_reporting_key"], op["_reporting_record"])
    return facts


def save(root, month, body, *, queries, guard, write_facts):
    if isinstance(body, dict) and body.get("kind") == "position_observe":
        from core.application.broker_holdings import position_reviews
        from core.application.position_measurement import fetch_review_observation
        return fetch_review_observation(root, month, body, queries=queries, guard=guard, read_positions=position_reviews)
    with guard.write_scope(root):
        if queries.month_reads.has_issued(root, month):
            raise ViewError("该月已发行，请先预览更正。", "month", 409)
        if isinstance(body, dict) and body.get("kind") == "position_measurement":
            from core.application.broker_holdings import confirm_position_measurement
            return confirm_position_measurement(root, month, body, queries=queries)
        key, record, _ = _prepare(root, month, body, queries=queries)
        facts = queries.report_files.presentation_facts(root)
        write_facts(root, _updated_facts(facts, key, record))
        queries.invalidate(root)
    return {"month": month, "saved": True}
