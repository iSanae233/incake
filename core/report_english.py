"""Translate the presentation layer of an already selected report."""
from copy import deepcopy
from core.contracts.period import month_last_day

from core.report_language import TABLES_EN, cutoff_title, group_title, period_title
from core.report_notes_english import project_notes


ISSUES = {
    "legacy_pnl_translation": "The historical profit or loss translation difference reconciles the current cumulative translation basis. It does not represent other comprehensive income or a capital transaction.",
    "unclassified_direct_equity": "Direct equity movements are shown separately according to the original postings. Their nature still needs clarification.",
    "unexplained_equity_difference": "Closing equity has an unexplained reconciliation difference. No balancing entry was added.",
    "legacy_accounting_version": "This column retains the profit or loss translation basis that applied before correction.",
    "archive_details_rebuilt": "The original issued totals are retained. Additional classifications, equity detail and supporting lines use the frozen inputs.",
    "row_identity_unavailable": "The issued row could not be linked to a unique frozen account. Its amount is retained and remains pending classification.",
    "instrument_intent_only": "The documented purpose applies to the verifiable cost of the designated instrument. Other instruments, cash and shared valuation adjustments are shown separately.",
    "unknown_liquidity": "Items without sufficient maturity or purpose evidence are included in the total and remain pending classification.",
    "comparison_unavailable": "No traceable comparative source is available.",
    "period_unavailable": "No traceable comparative source is available.",
    "unconfigured_currency": "Original currency balances are listed. Add the currency to reporting coverage before translation.",
    "missing_exchange_rate": "Original currency balances are listed. Translation requires a valid exchange rate.",
    "item_not_allocated": "The register item could not be tied to a unique ledger entry. The amount remains in the unallocated line.",
    "fixed_asset_unallocated": "Ledger amounts without reliable item-level support remain unallocated.",
    "mixed_instruments_unallocated": "Instrument costs come from the ledger. Cash and shared adjustments remain unallocated.",
    "range_equity_watermark_difference": "The months use different source snapshots or correction bases. The cumulative equity reconciliation therefore has a difference. Original issued amounts are retained.",
}


def issue_text(issue):
    code = issue.get("code")
    if code not in ISSUES:
        return issue
    message = issue.get("message", "")
    prefix, _, _ = message.partition("：")
    period = prefix if len(prefix) == 7 and prefix[4] == "-" else ""
    if not period and code in ("comparison_unavailable", "period_unavailable"):
        period = message[:7]
    return {**issue, "message": (f"{period_title(period)}: " if period else "") + ISSUES[code]}


def _journal(rows):
    return [{**row, **{key: group_title(row[key]) for key in ("l1", "cat") if key in row}} for row in rows]


def _legacy(payload, *, notes_source=None):
    result = {**payload}
    if "notes" in result:
        result["notes"] = project_notes(result["notes"], notes_source)
    for table, sides in (("bs", ("assets", "liabs")), ("is", ("inc", "exp"))):
        if table in result:
            section = result[table]
            result[table] = {**section, **{side: [{**group, "group": group_title(group["group"])}
                                                    for group in section.get(side, [])] for side in sides}}
    if "bs" in result and "total_note" in result["bs"]:
        result["bs"]["total_note"] = "Each column shows the balance at the end of its period. A cumulative total does not apply."
    cf = result.get("cf")
    if isinstance(cf, list):
        result["cf"] = [{**row, "label": group_title(row["label"])} for row in cf]
    elif isinstance(cf, dict):
        result["cf"] = {**cf, "rows": [{**row, "label": group_title(row["label"])} for row in cf["rows"]]}
    journal = result.get("journal")
    if isinstance(journal, list):
        result["journal"] = _journal(journal)
    elif isinstance(journal, dict):
        result["journal"] = {**journal, "months": [{**month, "rows": _journal(month["rows"])}
                                                  for month in journal["months"]]}
    return result


def view(payload, notes_source=None):
    result = deepcopy(payload)
    result["titles"] = TABLES_EN.copy()
    result["legacy"] = _legacy(result["legacy"], notes_source=notes_source)
    for column in result["columns"]:
        column["label"] = period_title(column["month"])
    for table in ("bs", "is", "cf", "equity"):
        for row in result[table + "_rows"]:
            row["label"] = group_title(row["label"])
            for capability in (*row["drilldowns"].values(), row.get("cumulative_drilldown")):
                if capability:
                    capability["title"] = row["label"]
    for rate in result["monthly_rates"]:
        rate["period_label"] = period_title(rate["period"]) if rate["as_of"] == month_last_day(rate["period"]).isoformat() else (
            f"{period_title(rate['period'])} (as of {cutoff_title(rate['as_of'])})")
    for rate in result["rates"]:
        month, role, *historical = rate["period"].split(":")
        if role == "historical":
            rate["period_label"] = f"{period_title(month)} original recognition in {period_title(historical[0])}"
        else:
            rate["period_label"] = f"{period_title(month)} {'opening' if role == 'opening' else 'closing'}"
    result["completeness"]["issues"] = [issue_text(issue) for issue in result["completeness"]["issues"]]
    return result


def drill(payload):
    result = deepcopy(payload)
    origin = result["origin"]
    origin["title"] = group_title(origin["title"])
    column = origin["column"]
    origin["period_label"] = period_title(column) if len(column) == 7 and column[4] == "-" else "Period total"
    for row in result["rows"]:
        if row["kind"] in ("scope", "category", "l1", "component"):
            row["label"] = group_title(row["label"])
    if journal := result.get("journal"):
        result["journal"]["months"] = [{**month, "rows": _journal(month["rows"])} for month in journal["months"]]
    return result
