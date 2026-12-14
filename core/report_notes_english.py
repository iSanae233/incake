"""English disclosures from bound policy inputs and the selected notes fields."""
from decimal import Decimal

from core.domain import accounting_policy as policy
from core.policy_disclosures import UNQUANTIFIED, ordered_estimates
from core.report_language import POLICY_LABELS, POLICY_VALUES, TABLES_EN, cutoff_title, group_title, period_title


SECTIONS = {
    "basis": ("Basis of Preparation and Material Accounting Policies", None),
    "policy_change": ("Changes in Accounting Policies", "There were no changes in accounting policies during this period."),
    "estimate_change": ("Changes in Accounting Estimates", "There were no changes in accounting estimates during this period."),
    "material_prior_error": ("Correction of Material Prior Period Errors", None),
    "reclassification": ("Reclassification of Financial Statement Items",
                         "No financial statement items were reclassified during this period. Comparative figures were not adjusted."),
    "cash": ("Cash and Cash Equivalents", None),
    "account_close": ("Account Closures", "No accounts were closed during this period."),
    "account_delete": ("Account Deletions", "No accounts were deleted during this period."),
    "supplemental_cost_basis": ("Changes in the Investment Register Cost Basis", None),
    "control_param": ("Technical Settings (no accounting change)", None),
}
DISPLAY = {
    "本账本列报事项": "Ledger disclosures", "本账投资辅助台账": "Investment register disclosures",
    "IAS 8.41-42（不适用）": "IAS 8.41–42 (not applicable)",
    "投资辅助台账的成本口径说明": "Investment register cost basis",
    "来源核对": "Source reconciliation", "账本控制规则": "Ledger control rules",
}
FORMATS = {
    "change_treatment": "Type of change", "decided_on": "Decision date", "effective_from": "Effective period",
    "reason": "Reason", "application_basis": "Basis for application", "standard": "Accounting standard",
    "apply_cn": "Method of application", "decision_items": "Changes by item", "changes": "Before and after",
    "before_archive": "Original issued version", "after_archive": "Corrected version",
    "decision_effect": "Impact at the decision date", "restatement": "Restatement by period",
    "effect_lines": "Financial impact", "direct_effect": "Depreciation in the current and future periods",
    "genesis_month": "First reporting period", "functional_currency": "Functional currency", "nature": "Nature of the misstatement",
    "evidence": "Information available at original issuance", "statements": "Adjustments by statement line",
    "comparatives": "Comparative adjustments", "opening": "Earliest comparative opening balances",
    "moves": "Items reclassified", "restated": "Comparatives restated", "display": "Account",
    "ccy": "Currency", "amount": "Closing balance", "asserted": "Recorded balance assertion",
    "opened": "Account opening date", "closed_date": "Account closure date", "accounts": "Accounts deleted",
    "months": "Periods affected", "entries": "Entries affected",
}
APPLICATION = {
    "prospective": "Prospective application; comparatives are not restated",
    "retrospective": "Retrospective application; comparatives are restated",
}
DELTAS = {"net_delta": "profit or loss", "assets_delta": "assets", "liabs_delta": "liabilities", "equity_delta": "equity"}
ASSET_FIELDS = {
    "折旧年限": "Useful life", "残值率": "Residual value rate", "折旧方法": "Depreciation method",
}
BASIS_EN = {
    "change_in_policy": "Change in accounting policy", "change_in_estimate": "Change in accounting estimate",
    "control_param": "Change in technical settings", "supplemental_cost_basis": "Change in investment register cost basis",
    "new_transactions": "Policy for new or substantially different transactions",
    "standard_transition": "First application of a new or amended standard",
    "impracticability": "Application from the earliest practicable period",
    "technical_configuration": "Change in technical settings",
}


def standard(value):
    if not value:
        return "Not applicable"
    return DISPLAY.get(value, value).replace("；", "; ")


def policy_value(key, value):
    if value is None or value == "—":
        return "Not separately specified; the policy default applies"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return "; ".join(f"{unit} {policy_value('', amount)}" for unit, amount in value.items()) or "Not set"
    if isinstance(value, (list, tuple)):
        return ", ".join(policy_value("", item) for item in value)
    if key.endswith("life_months"):
        return f"{value} months"
    if key.endswith("residual_rate"):
        return f"{(Decimal(str(value)) * 100).normalize():f}%"
    if key.endswith("_days"):
        return f"{value} days"
    return POLICY_VALUES.get(value, str(value))


def change_label(key, name=None):
    if key in POLICY_LABELS:
        return POLICY_LABELS[key]
    # Legacy per-asset estimates encode the known setting after the exact
    # stored item name. Do not translate the item name itself.
    if name and key.startswith(f"固定资产「{name}」"):
        setting = key.removeprefix(f"固定资产「{name}」")
        return f"{name} — {ASSET_FIELDS.get(setting, setting)}"
    return key


def _quoted(reason):
    return f"Reason, as recorded: “{reason}”" if reason else "The decision does not record a reason."


def _date(value):
    return cutoff_title(str(value)[:10]) if value else "not recorded"


def _months(values):
    return ", ".join(period_title(value) for value in values)


def _basis(fields, document, history):
    month = fields["genesis_month"]
    effective = policy.effective(month, document, history)
    currency = fields["functional_currency"]
    treatment = policy.treatment(effective)
    method = policy.setting(effective, "fixed_assets.method", "straight_line")
    life = policy.setting(effective, "fixed_assets.life_months", 36)
    rate = policy.setting(effective, "fixed_assets.residual_rate", "0.10")
    start = policy.setting(effective, "fixed_assets.start", "next_month")
    start_text = {"same_month": "in the acquisition month", "next_month": "in the month after acquisition"}.get(start, str(start))
    period = period_title(month, full=True)
    threshold = (effective.get("fixed_assets") or {}).get("capitalize_min")
    return f"First application of the accounting policies ({period})", [
        f"These policies took effect in {period}, the first reporting period. The baseline was frozen at the first close. "
        "For each subsequent change, record the period in which it takes effect and the reason for the change.",
        f"The functional currency is {currency}. Foreign currency transactions are recorded in their original currencies. "
        "Balances are revalued at the closing rates. All resulting exchange differences are recognized in profit or loss for the period.",
        f"Property, plant and equipment (IAS 16): {policy_value('', treatment)}. Depreciation method: {policy_value('', method)}. "
        f"Default useful life: {life} months. Residual value rate: {policy_value('residual_rate', rate)}. "
        f"Depreciation starts {start_text}. Capitalization threshold: {policy_value('', threshold) if threshold is not None else 'not set'}.",
        f"Crypto assets: {policy_value('', policy.crypto_measurement(effective))}.",
        f"Investment cost method: {policy_value('', policy.cost_method(effective))}. This affects the investment register and analysis only.",
        "First application is not a change in accounting policy. No prior-period adjustment disclosure under IAS 8.29 or restatement of comparatives is required.",
    ]


def application_basis(value):
    labels = {
         "no_prior_period_effect": "Comparative amounts are unaffected.",
        "required_transition": "The standard’s specific transition provisions require prospective application.",
        "earliest_practicable": "Applied from the earliest practicable period.",
    }
    code = value["code"]
    reference = value.get("standard_reference") or value.get("earliest_practicable_from")
    return " ".join(filter(None, (labels.get(code, code), f"({reference})" if reference else "", _quoted(value.get("reason")))))


def _effect_lines(effect, *, recorded):
    rows = []
    currency_rows = effect.get("monthly_by_currency", ()) if recorded else ()
    for row in currency_rows:
        before, after = Decimal(str(row["before"])), Decimal(str(row["after"]))
        rows.append(f"Depreciation in the effective period ({row['currency']}): {before:,.2f} → {after:,.2f} ({after-before:+,.2f}).")
    before, after = effect.get("monthly_before"), effect.get("monthly_after")
    if not currency_rows and before is not None and after is not None:
        before, after = Decimal(str(before)), Decimal(str(after))
        if recorded or abs(after - before) > Decimal("0.005"):
            rows.append(f"Monthly depreciation: {before:,.2f} → {after:,.2f} ({after-before:+,.2f}).")
    first, last = effect.get("last_period_before"), effect.get("last_period_after")
    if first and last and first != last:
        rows.append(f"Final depreciation period: {period_title(first)} → {period_title(last)}.")
    rewritten, closed = effect.get("entries_rewritten"), effect.get("restated_closed_months", 0)
    if rewritten:
        action = "The preview estimated recalculation of" if recorded else "Depreciation entries recalculated:"
        rows.append(f"{action} {rewritten} depreciation entries, of which {closed} are in closed periods."
                    if recorded else f"{action} {rewritten}, including {closed} in closed periods.")
    return rows


def _restatement(impact, month):
    base = impact.get("currency", "CNY")
    lines = []
    for row in impact["months"]:
        period = period_title(row["month"])
        deltas = "; ".join(f"{label}: {row[key]}" for key, label in DELTAS.items() if key in row)
        if deltas:
            edition = f" compared with original issue {row['before_archive']}" if row.get("before_archive") else " in the reissue preview"
            lines.append(f"{period}{edition}, change in {base}: {deltas}.")
        else:
            lines.append(f"{period}: no comparable amounts are available to quantify the impact.")
        if month is not None and month != row["month"]:
            continue
        costs = row.get("portfolio_costs") or ()
        lines.extend(f"{period} — {asset['name']} ({asset['symbol']}), investment register cost: "
                     f"{asset['before']} → {asset['after']} {asset['currency']} ({asset['delta']})." for asset in costs)
        if review := row.get("capitalization_review"):
            unit = review["currency"]
            lines.append(f"{period} capitalization threshold: {review['before']} → {review['after']} {unit}.")
            lines.extend(f"{label} “{asset['name']}”, original acquisition amount {asset['original_amount']} {asset['original_currency']}, "
                         "qualifies as property, plant and equipment under both thresholds."
                         for key, label in (("opening", "Opening asset"), ("purchases", "Purchase during the period"))
                         for asset in review.get(key, ()))
        if row.get("statements_unchanged"):
            lines.append(f"Amounts in all four financial statements for {period} agree with the original issue."
                         + (" The difference above concerns the investment register cost basis." if costs else ""))
        elif costs and all(key in row and not Decimal(row[key]) for key in DELTAS):
            lines.append(f"All listed financial statement changes for {period} are zero. The investment register uses the cost basis shown above.")
    if cumulative := impact["cumulative"]:
        if "net_delta" in cumulative:
            lines.append(f"Cumulative change in profit or loss: {cumulative['net_delta']} {base}.")
        closing = "; ".join(f"{label}: {cumulative[key]}" for key, label in DELTAS.items() if key != "net_delta" and key in cumulative)
        if closing:
            lines.append(f"Closing balance changes in the last affected period, {base}: {closing}.")
    return lines


def policy_effect(fields, raw, month):
    effect = fields.get("decision_effect") or raw.get("effect") or {}
    recorded = fields.get("effect_scope") == "decision" or fields.get("apply") == "retrospective"
    lines = _effect_lines(effect, recorded=recorded)
    for entry in fields.get("decision_items", ()):
        if entry["key"] == "fixed_assets.capitalize_min" and isinstance(entry["before"], dict):
            for unit in sorted(entry["before"].keys() & entry["after"].keys()):
                delta = Decimal(str(entry["after"][unit])) - Decimal(str(entry["before"][unit]))
                if delta and abs(delta) < Decimal(".01"):
                    action = "increased" if delta > 0 else "decreased"
                    lines.append(f"The {unit} threshold {action} by less than 0.01. The exact recorded threshold applies.")
    if impact := fields.get("restatement"):
        lines.extend(_restatement(impact, month))
    if lines:
        return lines
    fallback = fields.get("frozen_effect_lines", fields.get("effect_lines", ()))
    if not effect and fallback and any(
            text not in UNQUANTIFIED.values() and text != "本次决议未记录可可靠量化的金额影响" for text in fallback):
        # A legacy edition can retain wording for which the original structured
        # decision is unavailable. Preserve the recorded evidence verbatim.
        return ["Recorded impact (original wording):", *fallback]
    return {
        "change_in_policy": ["No reliably measurable financial impact was recorded for this policy change."],
        "change_in_estimate": ["No reliably measurable financial impact was recorded for this estimate change."],
        "control_param": ["This technical adjustment does not require financial impact disclosure under IAS 8."],
    }.get(fields.get("basis"), ["No reliably measurable financial impact was recorded."])


def _change(item, month, raw):
    fields = item["fields"]
    effective = period_title(fields["effective_from"])
    kind = fields.get("change_treatment") or fields.get("basis")
    title = BASIS_EN.get(kind, BASIS_EN.get(fields.get("basis"), SECTIONS[item["section"]][0]))
    decision = fields.get("decided_on")
    when = f"Approved on {_date(decision)}. " if decision else ""
    entries = fields.get("decision_items") or fields.get("changes", ())
    name = fields.get("item_name") or raw.get("item_name")
    items = [f"{change_label(entry['key'], name)}: {policy_value(entry['key'], entry['before'])} → "
             f"{policy_value(entry['key'], entry['after'])}." for entry in entries]
    heading = f"{item['id']} — {title} (effective {effective})"
    lines = [f"{when}{title}, effective {effective}. " + (" ".join(items) if items else "No individual settings were specified."),
             _quoted(fields.get("reason"))]
    if prior := fields.get("before_archive"):
        lines.append(f"This period was restated under the decision. The original issued version was {prior}.")
    if basis := fields.get("application_basis"):
        lines.append(application_basis(basis))
    elif fields.get("change_treatment") == "supplemental_cost_basis":
        lines.append(f"The revised cost basis applies to the investment register from {effective}.")
    elif fields.get("basis") == "control_param" and fields.get("apply") != "retrospective":
        lines.append("This is a technical setting change rather than a change in accounting policy or estimate. IAS 8 adjustment disclosures do not apply.")
    elif fields.get("apply") == "retrospective":
        periods = (fields.get("restatement") or {}).get("affected_months") or fields.get("restated_months") or ()
        lines.append(f"The decision applies retrospectively from {effective}. "
                     + (f"The comparison covers {_months(periods)}. " if periods else "No restatement period was recorded. ")
                     + "Previously issued versions retain their original basis.")
    else:
        lines.append(f"The decision applies prospectively from {effective}. Prior-period amounts and comparatives are not restated.")
    effects = policy_effect(fields, raw, month)
    if direct := fields.get("direct_effect"):
        ccy = fields["ccy"]
        heading = f"{item['id']} — Depreciation estimate for “{name}” (effective {effective})"
        lines += [
            f"Depreciation for “{name}” in the current period changed from {direct['current_before']} to {direct['current_after']} "
            f"{ccy} ({direct['current_delta']} {ccy}).",
            f"Future depreciation changes in {direct['months_changed']} periods from {effective}. Total future depreciation changes "
            f"from {direct['future_before']} to {direct['future_after']} {ccy} ({direct['future_delta']} {ccy}). "
            f"The final depreciation period changes from {direct['last_period_before'] or 'not recorded'} to {direct['last_period_after'] or 'not recorded'}.",
            "These amounts compare the depreciation schedules before and after this estimate using the register and policy at the time of issuance.",
        ]
    else:
        if fields.get("effect_scope") == "decision":
            lines.append("Financial impact of the decision at the approval date:")
        lines += effects
    if fields.get("pending"):
        lines.append("The decision is not yet effective and has not affected the financial statements for this period.")
    lines.append(f"Disclosure basis: {standard(fields.get('disclosure_ref'))}. Applicable standards: {standard(fields.get('standard'))}.")
    return heading, lines, {
        **fields, "basis_cn": title, "apply_cn": APPLICATION.get(fields.get("apply"), fields.get("apply")),
        "standard": standard(fields.get("standard")), "disclosure_ref": standard(fields.get("disclosure_ref")),
        **({"effect_lines": effects} if "effect_lines" in fields else {}),
        **({"frozen_effect_lines": effects} if "frozen_effect_lines" in fields else {}),
         "changes": [{**entry, "label": change_label(entry["key"], name),
                     "before": policy_value("", entry["before"]), "after": policy_value("", entry["after"]),
                     "tier_cn": title, "standard": standard(entry.get("standard"))} for entry in fields.get("changes", ())],
    }


def _error(fields, month):
    def delta(row):
        label = row["label"]
        key = row.get("key")
        if key and not key.startswith(("bs:detail:", "is:detail:")):
            label = group_title(label)
        return f"{label}: {row['before']} → {row['after']} {row['unit']} (adjustment {row['delta']})."

    periods = fields.get("comparatives") or [{**fields, "month": month}]
    lines = [f"Nature of the misstatement: {fields['nature']}", f"Information available at original issuance: {fields['evidence']}"]
    for period in periods:
        label = period_title(period["month"])
        lines.append(f"{label}: original edition {period['before_archive']}; corrected edition {period['after_archive']}.")
        rows = [f"{TABLES_EN.get(table.get('table'), group_title(table['title']))} — {delta(row)}"
                for table in period["statements"] for row in table["rows"]]
        lines += rows or ["No differences were identified in the reported amounts for this period."]
    opening = fields["opening"]
    if opening["available"]:
        label = period_title(opening["month"])
        lines += [f"{label} opening — {delta(row)}" for row in opening["rows"]] or [f"No opening balances were adjusted for {label}."]
    else:
        lines.append(f"The opening impact could not be quantified. Recorded reason: {opening['reason']}")
    return f"Correction of material prior period errors ({period_title(month)})", lines


def _other(kind, fields, month):
    name = fields.get("display") or fields.get("label")
    if kind == "material_prior_error":
        return _error(fields, month)
    if kind == "cash_negative":
        code, account = fields["ccy"], fields["account"]
        return f"Negative closing cash balance — {name}", [
            f"The closing balance for “{name}” ({account}) is {fields['amount']} {code}. The account is included in cash and cash equivalents in the balance sheet and cash flow statement.",
            ("A balance assertion for the same account and currency is recorded in the ledger. It does not establish whether the amount is a liability. Confirm the source, settlement arrangements and the institution’s explanation."
             if fields["asserted"] else "The balance comes from posted receipts and payments. No independent closing reconciliation is recorded. "
             "Opening balances, transfers and settlement need confirmation. The negative amount alone does not establish an overdraft or a timing difference."),
            "The closing balance is presented with the other cash balances and translated on the same basis at the closing exchange rate.",
        ]
    if kind == "account_close":
        return f"Closure of “{name}” ({fields['account']})", [
            f"The account was closed on {_date(fields['closed_date'])}. "
            + (f"It was opened on {_date(fields['opened'])}." if fields["opened"] else "No actual opening date is recorded."),
            "Transactions and issued statements before closure are retained. Posting stops on the closure date.",
            "The account remains listed and can be reopened.",
        ]
    if kind == "account_delete":
        accounts = fields["accounts"]
        facts = [f"{row['account']} — deletion recorded {_date(row.get('deleted_at'))}; ledger closure {_date(row.get('date'))}."
                 for row in accounts]
        removed = [row["account"] for row in accounts if row.get("mode") == "drop"]
        lines = [f"The account “{name}” was deleted.", *facts,
                 f"Previously posted transactions and issued statements are retained ({len(fields['months'])} accounting periods; {fields['entries']} entries). "
                 "Posting stops on the deletion date and the account no longer appears in the account list."]
        if removed:
            lines.append("Unused declarations removed with no history: " + ", ".join(removed) + ".")
        lines.append("Deletion cannot be undone. To use the same institution again, create a new account.")
        return f"Deletion of “{name}”", lines
    moves = [f"“{row.get('item', '')}” moved from “{group_title(row.get('from', ''))}” to “{group_title(row.get('to', ''))}”"
             + (f" ({row['amount']} {row.get('ccy', '')})." if row.get("amount") is not None else ".")
             for row in fields["moves"]]
    return f"Reclassification of financial statement items ({period_title(month)})", [
        *(moves or ["No individual items were specified."]), _quoted(fields.get("reason")),
        ("Comparatives were restated. Reclassification does not affect profit or loss or net assets."
         if fields["restated"] else "Reclassification changes presentation only. Profit or loss and net assets are unchanged and comparatives were not adjusted."),
        "Disclosure basis: IAS 1.41. Applicable standard: IAS 1.41–42.",
    ]


def _asset_sources(assets):
    return {row.get("id") or policy.make_id(row.get("name", ""), str(row.get("date", "")), row.get("cost", 0)): row
            for row in assets}


def _estimate_record(identifier, fields, sources):
    asset = sources.get(fields.get("asset_id") or str(identifier).partition("@")[0])
    if not asset:
        return {}
    estimates = ordered_estimates(asset)
    index = fields.get("estimate_index")
    if index is None:
        position = str(identifier).partition("#")[2]
        matches = [row for row in estimates if str(row["from"]) == fields["effective_from"]]
        record = matches[int(position) - 1] if position.isdecimal() and int(position) <= len(matches) else next(iter(matches), {})
    else:
        record = estimates[index]
    return {**record, "item_name": asset.get("name")}


def project_notes(doc, notes_source=None):
    if doc is None:
        return None
    document, history, assets = notes_source or ({}, {"genesis": None, "amendments": []}, ())
    decisions = {item.get("id"): item for item in history["amendments"]}
    source_assets = _asset_sources(assets)
    month = doc["month"]

    def item_text(item):
        fields = item["fields"]
        kind = item["kind"]
        if kind == "basis":
            heading, paragraphs = _basis(fields, document, history)
        elif kind in ("policy_change", "estimate_change", "control_param", "supplemental_cost_basis"):
            raw = decisions.get(item["id"]) or _estimate_record(item["id"], fields, source_assets)
            heading, paragraphs, fields = _change(item, month, raw)
        elif kind in ("material_prior_error", "cash_negative", "account_close", "account_delete", "reclassification"):
            heading, paragraphs = _other(kind, fields, month)
        else:
            return item
        return {**item, "heading": heading, "paragraphs": paragraphs, "fields": fields}

    sections = []
    for i, section in enumerate(doc["sections"], 1):
        title, empty = SECTIONS.get(section["key"], (section["title"], section["note"]))
        sections.append({**section, "no": str(i), "title": title, "standard": standard(section["standard"]),
                         "note": empty if section["empty"] else None, "items": [item_text(item) for item in section["items"]]})
    result = {**doc, "sections": sections}
    if "formats" in doc:
        result["formats"] = {kind: [{**row, "label": FORMATS.get(row["key"], row["label"])} for row in rows]
                             for kind, rows in doc["formats"].items()}
    return result


def register_disclosures(disclosures, history, assets):
    """Render the register's prepared decision facts in the disclosure vocabulary."""
    decisions = {row.get("id"): row for row in history["amendments"]}
    source_assets = _asset_sources(assets)

    def localize(record):
        raw = decisions.get(record["id"]) or _estimate_record(record["id"], record, source_assets)
        name = raw.get("item_name")
        fields = {**record, "decision_items": record["changes"]}
        title = BASIS_EN.get(record.get("change_treatment"), BASIS_EN.get(record["basis"], record["basis"]))
        return {
            **record, "basis_cn": title, "apply_cn": APPLICATION.get(record["apply"], record["apply"]),
            "disclosure_ref": standard(record["disclosure_ref"]),
            **({"application_basis_text": application_basis(record["application_basis"])} if record.get("application_basis") else {}),
            "changes": [{**row, "label": change_label(row["key"], name),
                         "before_text": policy_value(row["key"], row["before"]),
                         "after_text": policy_value(row["key"], row["after"]),
                         "standard": standard(row["standard"])} for row in record["changes"]],
            "effect_lines": policy_effect(fields, raw, None),
        }

    return {**disclosures, **{key: [localize(record) for record in disclosures[key]] for key in ("effective", "future")}}
