"""Translate verified single-account statements into the active book's journal."""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from core.application.channel_catalogue import statement_identity
from core.contracts.source_formats import window
from core.contracts.statement_csv import REASSIGN, StatementError
from core.journal.core import data
from importers.ingestion import Importer as BaseImporter


def registered(root, month, config, selected_channel):
    """Old books keep their registry. A full run needs only this book's formats."""
    from core import community_statements
    from core.contracts import importer_versions

    active = ({selected_channel} if selected_channel else {
        item["provider"] for item in community_statements.stored(root, month or None).values()
        if not month or item["start_month"] <= month
    })
    if not active:
        return
    versions = importer_versions.snapshot()
    channels = list(community_statements.providers())
    if month and any(key.startswith('csv_') for key in active):
        versions = community_statements.retained_versions(root, month, versions)
        known = {item['id'] for item in channels}
        for binding in community_statements.stored(root, month or None).values():
            key = binding['provider']
            if key not in known and key in active and binding.get('selection_version') and versions.get(key):
                channels.append(community_statements.retained_provider(binding))
                known.add(key)
    if "csv_local" in active and not any(c["id"] == "csv_local" for c in channels):
        from core.adapters.community_catalog import local_provider
        channels.append(local_provider())
    for channel in channels:
        provider = channel["id"]
        if provider in active and versions.get(provider):
            yield provider, Importer(root, month, channel, config), versions[provider]


def _metadata(path, row, binding, provider):
    # lineno is the CSV record during parsing, but becomes a journal line on
    # replay. Keep a separate immutable locator across that serialization.
    return data.new_metadata(str(path), row, {
        "source_row": Decimal(row),
        "source_account_id": binding["account_id"],
        "source_provider": provider,
        "source_format_id": binding["format_id"],
    })


def _text(meta, key, value):
    # A literal line break could look like an extraction section boundary.
    # Preserve the precise field as escaped metadata when flattening display text.
    if value and not value.isprintable():
        meta[key + "_json"] = json.dumps(value, ensure_ascii=True)
        return " ".join(value.splitlines())
    return value


def _entries(path, binding, facts, summary, provider, name, config, month):
    from importers.rules import capitalize_durables

    account, currency = binding["account"], binding["currency"]
    credit_card = binding.get("product", "deposit") == "credit_card"
    if (binding.get("product", "deposit") not in ("credit_card", "deposit")
            or not account.startswith("Liabilities:" if credit_card else "Assets:")):
        raise StatementError(REASSIGN)
    if not config.get("_ledger_root"):
        # A pure facts translation must never consult the process's default book.
        config = {"_rules": [], "_policy": {}, "_policy_changes": {"genesis": None, "amendments": []}, **config}
    start, end = window(month)
    entries = []
    for row in facts["transactions"]:
        currency = row.get("currency") if binding.get("currencies") else binding["currency"]
        if currency not in binding.get("currencies", [binding["currency"]]):
            raise StatementError(REASSIGN)
        day = date.fromisoformat(row["booking_date"])
        if not start <= day < end:
            raise StatementError("流水日期与所选月份不一致，请核对原件。")
        meta = _metadata(path, row["row"], binding, provider)
        meta["payment_method"] = (binding.get("format_name") or binding.get("format_id") or "本机 CSV") if provider == "csv_local" else name
        if row["native_id"] is not None:
            # References can be repeated or absent. They are never event IDs
            # for native deduplication and they do not establish ownership.
            meta["source_native_id"] = _text(meta, "source_native_id", row["native_id"])
        description = _text(meta, "source_description", row["description"])
        delta = Decimal(row["account_delta"])
        # account_delta and statement balances already follow journal signs.
        # A card credit can be a refund or a payment. Neither an income keyword
        # nor a positive sign is enough to settle that decision.
        counter = (config.get("unknown_income_account", "Income:Uncategorized") if delta > 0 and not credit_card else
                   config.get("unknown_expense_account", "Expenses:Uncategorized"))
        tags = frozenset({"confirmation-needed"}) if credit_card and delta > 0 else data.EMPTY_SET
        entries.append(data.Transaction(meta, day, "*", None, description, tags, data.EMPTY_SET, [
            data.Posting(account, data.Amount(delta, currency), None, None, None, None),
            data.Posting(counter, None, None, None, None, None),
        ]))
    if summary["complete"] and summary["closing"] is not None:
        if binding.get("currencies"):
            raise StatementError(REASSIGN)
        closing = max(summary["declared"], key=lambda interval: interval["end"])
        meta = _metadata(path, closing["row"], binding, provider)
        entries.append(data.Balance(meta, end, account, data.Amount(Decimal(summary["closing"]), currency),
                                    None, None))
    # Apply the existing month-specific merchant rules without allowing a
    # matching keyword to bypass the book's fixed-asset review policy.
    if credit_card:
        purchases = [i for i, entry in enumerate(entries)
                     if isinstance(entry, data.Transaction) and entry.postings[0].units.number < 0]
        classified = capitalize_durables([entries[i] for i in purchases], config=config, classify_options={})
        for i, entry in zip(purchases, classified, strict=True):
            entries[i] = entry
        return entries
    return capitalize_durables(entries, config=config, classify_options={})


class Importer(BaseImporter):
    def __init__(self, root, month, channel, config):
        self.root = Path(root).resolve()
        if config.get("_ledger_root") and Path(config["_ledger_root"]).resolve() != self.root:
            raise StatementError(REASSIGN)
        self.month = month
        self.config = {**config, "_ledger_root": self.root}
        self.community_provider = channel["id"]
        self.label = channel["name"]
        self.statement_summary = None
        self.source_coverage = ()

    def _read(self, filepath):
        from core.community_statements import read_statement

        path = Path(filepath)
        identity = statement_identity(path.name)
        if not identity or identity[0] != self.community_provider or path.suffix.lower() != ".csv":
            raise StatementError(REASSIGN)
        provider, account_id, month = identity
        if self.month and month != self.month:
            raise StatementError(REASSIGN)
        binding, facts, summary = read_statement(self.root, month, provider, account_id, path)
        units = facts.get("currencies") or [facts["currency"]]
        if (binding["account_id"] != account_id
                or not set(units) <= set(binding.get("currencies", [binding["currency"]]))):
            raise StatementError(REASSIGN)
        return binding, facts, summary, month

    def identify(self, filepath):
        identity = statement_identity(Path(filepath).name)
        if not identity or identity[0] != self.community_provider:
            return False
        self._read(filepath)
        return True

    def account(self, filepath):
        return self._read(filepath)[0]["account"]

    def extract(self, filepath, existing=None):
        self.statement_summary = None
        self.source_coverage = ()
        binding, facts, summary, month = self._read(filepath)
        from core import community_statements
        from core.adapters import community_catalog
        self.statement_version = None
        if binding.get('provider') and binding['provider'] != community_catalog.LOCAL:
            meta, _ = community_statements._format(binding, historical=True)
            self.statement_version = community_catalog.definition_version(meta)
        entries = _entries(filepath, binding, facts, summary, self.community_provider,
                           binding.get('format_name') or self.label, self.config, month)
        self.source_coverage = tuple((date.fromisoformat(p["start"]), date.fromisoformat(p["end"]))
                                     for p in summary["declared"])
        self.statement_summary = summary
        return entries
