"""Validate and preview ordinary manual settlements over one physical ledger."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import defaultdict
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, localcontext
import hashlib
import hmac
import json
import os
import secrets
import time

from core.journal.core.data import Transaction
from babel.numbers import get_currency_precision

from core.account_declarations import cash_of
from core.application.account_availability import funding_accounts
from core.contracts.errors import CorrectionError
from core.domain import durable_fx, manual_double
from core.domain.account_vocabulary import legal_tender
from core.domain.manual_block import META_ID
from core.entry_records import _amount, account_choices, valid_date, version_of, content_of
from core.review_inputs import account_catalog


_TOKEN_KEY = secrets.token_bytes(32)
_TOKEN_LIFETIME = 1800
ZERO = Decimal(0)


def account_options(root, when, *, policy_files, prior=None):
    pol = policy_files.optional_projection(root) or {}
    configured = list(policy_files.currencies(root))
    funding = {row["account"] for row in funding_accounts(root, as_of=when)}
    catalog = account_catalog(root, policy_files=policy_files)
    from core.domain.manual_entries import original_posting_side

    roles = {}
    retained = {p.account for p in prior.postings} if prior is not None else set()
    for row in account_choices(root, when, pol=pol, retained_accounts=retained):
        if not row["allowed"]:
            continue
        account = row["account"]
        declared = catalog[account]
        role = None
        retained_side = None
        if declared.get("counter_primary"):
            retained_side = original_posting_side(prior, account)
            if retained_side is None:
                continue
        if declared.get("counter_origin"):
            role = "counterparty"
        elif account in funding:
            role = "funding"
        elif row["root"] in ("Expenses", "Income") and not account.endswith(":Uncategorized"):
            role = "expense" if row["root"] == "Expenses" else "income"
        if role:
            primary = declared.get("counter_primary") or account
            family = [primary, *(name for name, member in catalog.items() if member.get("counter_primary") == primary)]
            roles[account] = dict(account=account, name=row["name"], role=role,
                                  currencies=configured if role == "counterparty" else row["currencies"],
                                  normal_side="debit" if row["root"] in ("Assets", "Expenses") else "credit",
                                  **({"counter_label": declared["counter_label"]} if role == "counterparty" else {}),
                                  **({"retained_side": retained_side} if retained_side else {}),
                                  _declared=declared["currencies"], _family=sorted(set(family)))
    return roles


def _minor_unit(currency):
    return Decimal(1).scaleb(-get_currency_precision(currency))


def _decimal(value, field):
    from core.domain.manual_entries import EntryError

    try:
        if not isinstance(value, str):
            raise EntryError("金额须为十进制字符串。", field)
        return _amount(value, field)
    except EntryError as exc:
        raise CorrectionError(str(exc), field) from exc


def _clean_request(payload):
    if not isinstance(payload, dict) or set(payload) - set(manual_double.FIELDS) or payload.get("kind") != manual_double.KIND:
        raise CorrectionError("请填写一笔完整的复式记账。", "kind")
    day = valid_date(payload.get("date"))
    currency = payload.get("currency")
    if not isinstance(currency, str) or currency not in legal_tender(day):
        raise CorrectionError("请选择有效法币。", "currency")
    amount = _decimal(payload.get("amount"), "amount")
    request = dict(kind=manual_double.KIND, date=day.isoformat(), amount=format(amount, "f"), currency=currency)
    for side in ("debit", "credit"):
        value = payload.get(side)
        if not isinstance(value, dict) or set(value) != {"account"} or not isinstance(value["account"], str):
            raise CorrectionError("请选择一个有效科目。", side)
        request[side] = {"account": value["account"]}
    if request["debit"] == request["credit"]:
        raise CorrectionError("借贷两端不能使用同一科目。", "credit")
    settlements = payload.get("settlements")
    if settlements is None:
        settlements = []
    if not isinstance(settlements, list) or len(settlements) > 8:
        raise CorrectionError("请核对原币抵账项目。", "settlements")
    cleaned = []
    used = set()
    for index, leg in enumerate(settlements):
        field = f"settlements.{index}"
        allowed = {"currency", "basis", "amount", "equivalent", "source"}
        if not isinstance(leg, dict) or set(leg) - allowed:
            raise CorrectionError("请填写完整原币抵账项目。", field)
        original = leg.get("currency")
        if not isinstance(original, str) or original not in legal_tender(day) or original == currency or original in used:
            raise CorrectionError("每种不同的原币只能抵扣一次。", f"{field}.currency")
        used.add(original)
        basis = leg.get("basis")
        if basis not in ("agreed", "historical"):
            raise CorrectionError("请选择历史报价或实际约定。", f"{field}.basis")
        item = dict(currency=original, basis=basis)
        if leg.get("amount") not in (None, ""):
            item["amount"] = format(_decimal(leg["amount"], f"{field}.amount"), "f")
        if basis == "agreed":
            source = leg.get("source")
            if not isinstance(source, str) or not source.strip() or len(source) > 500:
                raise CorrectionError("请输入实际约定或单据的依据。", f"{field}.source")
            item.update(equivalent=format(_decimal(leg.get("equivalent"), f"{field}.equivalent"), "f"),
                        source=source.strip())
        elif "equivalent" in leg or "source" in leg:
            raise CorrectionError("历史报价由账本核实。", field)
        cleaned.append(item)
    if cleaned:
        request["settlements"] = cleaned
    note, payee = (payload.get(key, "") for key in ("note", "payee"))
    if not isinstance(note, str) or not isinstance(payee, str):
        raise CorrectionError("请填写有效的说明或对方。", "note")
    return request, day, note.strip(), payee.strip()


def _balances(root, day, scope, *, queries, prior):
    balances = {account: defaultdict(Decimal) for account in scope}
    owners = {name: owner for owner, family in scope.items() for name in family}
    original = (prior.meta or {}).get(META_ID) if prior is not None else None
    for txn in queries.load(root).entries:
        if not isinstance(txn, Transaction) or txn.date > day or original and (txn.meta or {}).get(META_ID) == original:
            continue
        for posting in txn.postings:
            owner = owners.get(posting.account)
            if owner is None or not posting.units:
                continue
            if posting.cost is not None:
                raise CorrectionError("该往来的原币余额不能用日常抵账直接处理。", "settlements")
            balances[owner][posting.units.currency] += posting.units.number
    return {account: {currency: format(amount, "f") for currency, amount in sorted(rows.items()) if amount}
            for account, rows in balances.items()}


def _quotes(root, day, requested, target, *, queries, fetch):
    from core.application.durable_pricing import _historic_observations
    from core.application.manual_prepayment import local_quote

    observed, missing = {}, []
    for item in requested:
        if item["basis"] != "historical":
            continue
        quote = durable_fx.QuoteRequest(durable_fx.TRANSACTION_DATE, day, item["currency"], target)
        found = local_quote(root, quote, queries=queries)
        if found:
            observed[quote] = (*found, "账内历史报价")
        else:
            missing.append(quote)
    if missing and fetch is not None and os.environ.get("LEDGER_CORRECTION_OFFLINE") != "1":
        observed.update(_historic_observations(missing, fetch))
    return {quote.currency: dict(observed_on=on, rate=format(rate, "f"), source=provider)
            for quote, (on, rate, provider) in observed.items()}


def _converted(request, opposing, quotes):
    target = request["currency"]
    remaining = Decimal(request["amount"])
    result = []
    with localcontext() as context:
        context.prec = 60
        for index, leg in enumerate(request.get("settlements", ())):
            field = f"settlements.{index}"
            currency = leg["currency"]
            available = opposing.get(currency, ZERO)
            if available <= 0:
                raise CorrectionError("该原币没有可抵账的相反方向余额。", field, "settlement_balance_changed", 409)
            amount = Decimal(leg.get("amount", available))
            if amount > available:
                raise CorrectionError("原币抵账额不能超过已有余额。", f"{field}.amount")
            if leg["basis"] == "agreed":
                equivalent = Decimal(leg["equivalent"])
                rate = equivalent / amount
                observed_on, source = request["date"], leg["source"]
            else:
                evidence = quotes.get(currency)
                if evidence is None:
                    raise CorrectionError("缺少可核实的业务日历史汇率，可输入真实约定折抵额。",
                                          field, "missing_settlement_rate", 409)
                rate = Decimal(evidence["rate"])
                observed_on, source = evidence["observed_on"], evidence["source"]
                minor = _minor_unit(target)
                equivalent = (amount * rate).quantize(minor, rounding=ROUND_HALF_UP)
                if "amount" not in leg and equivalent > remaining:
                    amount = min(amount, (remaining / rate).quantize(_minor_unit(currency), rounding=ROUND_DOWN))
                    equivalent = (amount * rate).quantize(minor, rounding=ROUND_HALF_UP)
            if amount <= 0 or equivalent <= 0 or equivalent > remaining:
                raise CorrectionError("此原币抵账额换算后须大于零，且不能超过本笔剩余金额。", field)
            remaining -= equivalent
            result.append(dict(currency=currency, basis=leg["basis"], amount=format(amount, "f"),
                               equivalent=format(equivalent, "f"), source=source, observed_on=observed_on,
                               requested_on=request["date"], rate=format(rate, ".15f").rstrip("0").rstrip(".")))
    return result


def _token_encode(value):
    body = urlsafe_b64encode(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).decode()
    return body + "." + hmac.new(_TOKEN_KEY, body.encode(), hashlib.sha256).hexdigest()


def _token_read(token):
    if isinstance(token, str) and len(token) <= 32000:
        message, _, signature = token.partition(".")
        actual = hmac.new(_TOKEN_KEY, message.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(actual, signature):
            try:
                value = json.loads(urlsafe_b64decode(message))
                if time.time() <= value["expires"]:
                    return value["basis"]
            except (ValueError, KeyError, TypeError):
                pass
    raise CorrectionError("请重新预览这笔跨币抵账。", "preview_token", "settlement_preview_stale", 409)


def _prior_key(prior):
    return dict(id=(prior.meta or {}).get(META_ID), version=version_of(content_of(prior))) if prior is not None else None


def prepare(root, payload, *, queries, prior=None, preview=False, fetch=None, frozen=None):
    request, day, note, payee = _clean_request(payload)
    roles = account_options(root, day, policy_files=queries.report_files.policy_files, prior=prior)
    selected = {side: request[side]["account"] for side in ("debit", "credit")}
    for side, account in selected.items():
        if account not in roles or request["currency"] not in roles[account]["currencies"]:
            raise CorrectionError("该科目在所选日期不能用于这笔记账。", side)
        if roles[account].get("retained_side", side) != side:
            raise CorrectionError("历史往来科目只能保留在原来的借贷方向。", side)
    parties = {side: account for side, account in selected.items() if roles[account]["role"] == "counterparty"}
    if all(roles[account]["role"] in ("expense", "income") for account in selected.values()):
        raise CorrectionError("日常记账至少有一侧是资金或往来。", "credit")
    requested = request.get("settlements", [])
    if requested and len(parties) != 1:
        raise CorrectionError("跨币抵账须明确对应一个往来科目。", "settlements")
    party = next(iter(parties.values()), None) if len(parties) == 1 else None
    saved = manual_double.record_of(prior) if prior is not None else None
    if requested and roles[party].get("retained_side") and not (saved and saved["request"] == request):
        raise CorrectionError("历史往来科目只能保留原凭证已有的折抵分录。", "settlements")
    scope = {account: roles[account]["_family"] for account in parties.values()}
    if len(parties) == 2 and set.intersection(*(set(family) for family in scope.values())):
        raise CorrectionError("同一往来的历史明细不能互相划转。", "credit")
    before = _balances(root, day, scope, queries=queries, prior=prior)
    basis = dict(root=queries.scopes.root_key(root), request=request, before=before, scope=scope, prior=_prior_key(prior))
    token = payload.get("preview_token")
    if preview and requested and saved and saved["request"] == request:
        basis["saved_settlement"] = True
        return _normalize(request, note, payee, saved, roles, before, basis)
    if preview:
        quote_facts = _quotes(root, day, requested, request["currency"], queries=queries, fetch=fetch) if requested else {}
    elif not token and frozen is None and saved and saved["request"] == request:
        return _normalize(request, note, payee, saved, roles, before, None)
    elif token or frozen is not None or requested:
        receipt = {**frozen, "root": basis["root"]} if frozen is not None else _token_read(token)
        if {key: receipt.get(key) for key in basis} != basis:
            raise CorrectionError("凭证或往来余额已有变化，请重新预览。", "preview_token", "settlement_preview_stale", 409)
        if receipt.get("saved_settlement"):
            return _normalize(request, note, payee, saved, roles, before, None)
        quote_facts = receipt["quotes"]
    else:
        quote_facts = {}
    basis["quotes"] = quote_facts
    sign = 1 if selected["credit"] == party else -1
    opposing = {currency: Decimal(value) * sign for currency, value in before.get(party, {}).items()}
    settlements = _converted(request, opposing, basis.get("quotes") or {})
    record = dict(request=request, settlement_account=party, settlements=settlements, counterparties=list(parties.values()),
                  funding_accounts=[account for account in selected.values() if roles[account]["role"] == "funding"])
    return _normalize(request, note, payee, record, roles, before, basis)


def _normalize(request, note, payee, record, roles, before, basis):
    debit, credit = (request[side]["account"] for side in ("debit", "credit"))
    normalize = {account for account, units in _changed_units(record).items()
                 if roles[account]["role"] == "counterparty" and roles[account]["_declared"]
                 and set(units) - set(roles[account]["_declared"])}
    return dict(kind=manual_double.KIND, date=request["date"], amount=Decimal(request["amount"]),
                currency=request["currency"], account=debit, to_account=credit, category=None, label="复式记账",
                note=note, payee=payee, double_record=record, _basis=basis, _roles=roles, _before=before,
                normalize_counters=normalize, user_counter_account=record["settlement_account"])


def _changed_units(record):
    deltas = defaultdict(lambda: defaultdict(Decimal))
    for side, account, amount, currency, _ in manual_double.posting_rows(record):
        deltas[account][currency] += amount if side == "debit" else -amount
    return deltas


def create_intent(root, payload, *, queries):
    """Use the same manual ID when a client retries one checked create request."""
    if not payload.get("preview_token"):
        return None, None
    request, _, note, payee = _clean_request(payload)
    receipt = _token_read(payload["preview_token"])
    identifier = receipt.get("intent_id")
    if (not identifier or receipt["root"] != queries.scopes.root_key(root)
            or receipt["prior"] is not None or receipt["request"] != request):
        raise CorrectionError("这笔记账与原预览不同，请重新预览。", "preview_token", "settlement_preview_stale", 409)
    previous = queries.entry_files.manual_index(root).get(identifier)
    if previous is not None:
        txn = previous["txn"]
        record = manual_double.record_of(txn)
        if (not record or record["request"] != request or (txn.narration or "") != (note or "复式记账")
                or (txn.payee or "") != payee):
            raise CorrectionError("这次预览对应的凭证已有变化，请重新预览。",
                                  "preview_token", "settlement_preview_stale", 409)
    elif identifier in queries.entry_files.planned_manual_ids(root):
        raise CorrectionError("凭证编号已占用，请重新预览。", "preview_token", "settlement_preview_stale", 409)
    return identifier, previous


def present(root, prepared, *, queries):
    record, roles, before = (prepared[key] for key in ("double_record", "_roles", "_before"))
    result = []
    for side, account, amount, currency, price_total in manual_double.posting_rows(record):
        row = dict(account=account, name=roles[account]["name"], side=side, amount=format(amount, "f"), currency=currency)
        if price_total:
            row["price_total"] = dict(amount=format(price_total[0], "f"), currency=price_total[1])
        result.append(row)
    deltas = _changed_units(record)
    balances = []
    for account, units in before.items():
        request = record["request"]
        for currency in sorted(set(units) | set(deltas[account]) | {request["currency"]}):
            start = Decimal(units.get(currency, 0))
            end = start + deltas[account][currency]
            opposite = (start > 0 if request["credit"]["account"] == account else start < 0)
            normal = roles[account]["normal_side"]
            sign = 1 if normal == "debit" else -1
            balances.append(dict(account=account, name=roles[account]["name"], currency=currency,
                                 before=format(start * sign or ZERO, "f"), after=format(end * sign or ZERO, "f"),
                                 normal_side=normal,
                                 before_side="debit" if start > 0 else "credit" if start < 0 else "zero",
                                 balance_side="debit" if end > 0 else "credit" if end < 0 else "zero",
                                 settleable=opposite and currency != request["currency"]))
    cash = cash_of(root)
    effects = [dict(account=account, name=roles[account]["name"], currency=currency, amount=format(amount, "f"))
               for account, currencies in deltas.items() if account in cash
               for currency, amount in currencies.items() if amount]
    basis = dict(prepared["_basis"])
    if basis["prior"] is None:
        from core.entry_records import _mint_id
        basis["intent_id"] = _mint_id(root, entry_files=queries.entry_files)
    token = _token_encode(dict(expires=time.time() + _TOKEN_LIFETIME, basis=basis))
    return dict(preview_token=token, postings=result, balances=balances,
                cash_effects=effects, settlements=record["settlements"])
