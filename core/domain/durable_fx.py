"""Acquisition quote identity and cost calculation over trusted observations."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from core.contracts.period import month_last_day


FIELD = "durable_fx"
TRANSACTION_DATE = "transaction_date"
MONTH_END = "month_end"


@dataclass(frozen=True)
class QuoteRequest:
    basis: str
    requested_on: date
    currency: str
    base: str


def _quote_request(decision, transaction_date, original, base):
    stored = decision.get(FIELD) or {}
    basis = stored.get("basis") if isinstance(stored, dict) else None
    if basis not in (TRANSACTION_DATE, MONTH_END):
        basis = MONTH_END if decision.get("durable") is True else TRANSACTION_DATE
    day = (month_last_day(transaction_date.strftime("%Y-%m"))
           if basis == MONTH_END else transaction_date)
    return QuoteRequest(basis, day, original, base)


def quote_requests(facts, decision, transaction_date):
    base = facts["currency"]
    if "principal_parts" in facts:
        required = (ccy for ccy in facts["principal_parts"] if ccy not in facts["source_costs"] and ccy != base)
    else:
        original = facts["original_ccy"]
        required = (original,) if original != base and facts["source_rate"] is None else ()
    return tuple(_quote_request(decision, transaction_date, ccy, base) for ccy in required)


def quote_record(request, on, rate, provider):
    return {"basis": request.basis, "requested_on": request.requested_on.isoformat(),
            "observed_on": on, "currency": request.currency, "base": request.base,
            "rate": format(rate, "f"), "provider": provider}


def is_observation(requested_on, actual):
    """Accept a provider's reported last fixing, including ordinary closures."""
    try:
        observed = date.fromisoformat(actual)
    except (TypeError, ValueError):
        return False
    return observed.isoformat() == actual and 0 <= (requested_on - observed).days <= 7


def recorded_observation(request, decision):
    stored = recorded_quotes(decision).get(request.currency)
    if not isinstance(stored, dict) or any(stored.get(field) != expected for field, expected in (
            ("basis", request.basis), ("requested_on", request.requested_on.isoformat()),
            ("currency", request.currency), ("base", request.base))):
        return None
    try:
        rate = Decimal(stored["rate"])
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return None
    on = stored.get("observed_on")
    if rate.is_finite() and rate > 0 and is_observation(request.requested_on, on):
        return on, rate
    return None


def recorded_quotes(decision):
    stored = decision.get(FIELD)
    if not isinstance(stored, dict):
        return {}
    if isinstance(stored.get("quotes"), dict):
        return {ccy: quote for ccy, quote in stored["quotes"].items() if isinstance(quote, dict) and quote.get("rate")}
    return {stored["currency"]: stored} if stored.get("currency") and stored.get("rate") else {}


def fx_components_wire(cost):
    return [{**component, **{key: format(component[key], "f") for key in ("amount", "rate", "cost")}}
            for component in cost.get("fx_components", ())]


def posted_observation(request, facts, registration, transaction_date):
    """Keep the original posted valuation when the full purchase identity agrees."""
    if (registration.get("currency") != request.base
            or str(registration.get("date")) != transaction_date.isoformat()):
        return None
    if "principal_parts" in facts:
        component = next((row for row in registration.get("fx_components", ())
                          if row.get("currency") == request.currency), None)
        if component is None or component.get("fx_basis") != request.basis:
            return None
        return _posted_rate(request, facts["principal_parts"][request.currency], component.get("amount"),
                            component.get("cost"), component.get("rate"), component.get("fx_date"))
    if registration.get("original_ccy") != request.currency or registration.get("fx_basis") != request.basis:
        return None
    return _posted_rate(request, facts["original_amount"], registration.get("original_amount"),
                        registration.get("cost"), registration.get("fx_rate"), registration.get("fx_date"))


def _posted_rate(request, expected, original, cost, rate, on):
    try:
        original, cost, rate = (Decimal(str(value)) for value in (original, cost, rate))
    except (InvalidOperation, ValueError):
        return None
    if (rate.is_finite() and rate > 0 and original == expected
            and cost == original * rate and is_observation(request.requested_on, on)):
        return on, rate
    return None


def acquisition_cost(facts, decision, transaction_date, lookup):
    if "principal_parts" in facts:
        def observed(ccy, base):
            request = _quote_request(decision, transaction_date, ccy, base)
            observation = recorded_observation(request, decision) or lookup(request)
            return (*observation, request.basis) if observation else None

        return _component_cost(facts, observed, transaction_date)
    amount, base = facts["original_amount"], facts["currency"]
    result = {"account": facts["account"], "cost": amount, "currency": base}
    if facts["original_ccy"] == base:
        return result
    source_rate = facts["source_rate"]
    if source_rate is not None:
        return _converted(result, facts, (transaction_date.isoformat(), source_rate), "source")
    request, = quote_requests(facts, decision, transaction_date)
    observation = recorded_observation(request, decision) or lookup(request)
    if observation is None:
        return None
    return _converted(result, facts, observation, request.basis)


def acquisition_estimate(facts, lookup, transaction_date):
    if "principal_parts" in facts:
        def estimated(ccy, base):
            observation = lookup(ccy, base)
            return (*observation, "estimate") if observation else None

        return _component_cost(facts, estimated, transaction_date)
    base = facts["currency"]
    observation = lookup(facts["original_ccy"], base)
    if observation is None:
        return None
    result = {"account": facts["account"], "cost": facts["original_amount"], "currency": base}
    return _converted(result, facts, observation, "estimate")


def _component_cost(facts, lookup, transaction_date):
    base = facts["currency"]
    components = []
    for ccy, amount in facts["principal_parts"].items():
        observed = facts["source_costs"].get(ccy)
        if ccy == base or observed is not None:
            cost = amount if ccy == base else observed
            day, rate, basis = transaction_date.isoformat(), cost / amount, "source"
        else:
            quote = lookup(ccy, base)
            if quote is None:
                return None
            day, rate, basis = quote
            cost = amount * rate
        components.append(dict(currency=ccy, amount=amount, rate=rate, fx_date=day, fx_basis=basis, cost=cost))
    return {"account": facts["account"], "currency": base, "cost": sum(c["cost"] for c in components),
            "original_amount": facts["original_amount"], "original_ccy": facts["original_ccy"],
            "fx_components": components}


def _converted(result, facts, observation, basis):
    on, rate = observation
    return {**result, "cost": result["cost"] * rate, "original_amount": facts["original_amount"],
            "original_ccy": facts["original_ccy"], "fx_rate": rate, "fx_date": on, "fx_basis": basis}
