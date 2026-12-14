"""Facts observed when a policy decision was made, with replay for older ledgers."""
from core.domain import policy_rules as policy
from core.domain.accounting_policy import scheduled_setting
from core.domain.policy_catalog import value_at


def decision_items(amendment, base, pol):
    if "items" in amendment:
        return amendment["items"]
    # Older decisions recorded only their new values. Preserve a missing prior
    # value as unknown, even if today's engine supplies a default for that key.
    return _items(amendment.get("set") or {}, base, pol, lambda key, body: policy.get(key, None, body))


def _items(settings, base, pol, read_value):
    rows = []
    for key, after in settings.items():
        tier, standard = policy.classify(key, pol or {})
        rows.append(dict(key=key, before=read_value(key, base), after=after,
                         tier=tier, standard=standard))
    return rows


def proposed_items(amendment, pol, history):
    """Use the candidate's position in the same ordered timeline as the engines."""
    position = (amendment["effective_from"], amendment["id"])
    prior = [row for row in history["amendments"]
             if (str(row["effective_from"]), str(row.get("id"))) < position]
    base = policy.effective(amendment["effective_from"], pol, {**history, "amendments": prior})
    for key in amendment["set"].keys() & {"invest.benchmark", "audit.coverage_window_days"}:
        old = scheduled_setting(key, amendment["effective_from"], pol, history,
                                value_at(key, {}), before_id=amendment["id"])
        policy._set_dotted(base, key, old)
    return _items(amendment["set"], base, pol, value_at)


def updated_projection(projection, history, settings):
    """Apply the last scheduled value of each touched key, retaining other local settings."""
    for row in policy._ordered_changes(history)["amendments"]:
        for key, value in (row.get("set") or {}).items():
            if key in settings:
                policy._set_dotted(projection, key, value)
    return projection
