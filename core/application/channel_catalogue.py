"""Query the bundled source definitions for the settings and account use cases."""
from core.adapters.channel_catalogue_file import _read_channel_file, read_channel_definitions
from core.contracts.channel_schema import (
    MONTH_RE, MULTIPLE_WALLETS, ROLE_ENRICHMENT, ROLE_SOURCE, channel_for_filename,
    filename_month, instance_mode, is_enrichment, is_multi, role, select_channel, target_name, wallet_target, statement_target, statement_identity,
)
from core.contracts.source_formats import wallet_filename


def by_id(identifier):
    # Native definitions have always had priority over optional CSV rules.
    # Never start a CSV reader just to resolve a bundled bank or wallet.
    native = select_channel(_read_channel_file(), identifier)
    return native if native is not None else select_channel(read_channel_definitions(), identifier)

def owner_of(name):
    # Only account-specific csv_* originals can belong to optional formats.
    # Identifying an unrelated or unknown file must not invoke a CSV reader.
    identity = statement_identity(name)
    load = read_channel_definitions if identity and identity[0].startswith('csv_') else _read_channel_file
    return channel_for_filename(load(), name)


def enrichment_channels():
    document = _read_channel_file()
    return [row for row in document.get("channels") or [] if is_enrichment(row)]


def api_channels():
    """Return the bundled metadata for credential-backed sources."""
    document = _read_channel_file()
    return [row for row in document.get("channels") or [] if row.get("kind") == "api"]


def bank_identity(source):
    """Display-only bank details from the account source, independent of its user label."""
    if not source.get("tail") or not source.get("channel"):
        return {}
    bank = select_channel(_read_channel_file(), source["channel"])
    if not bank or not bank.get("account_statement"):
        return {}
    return {"bank": {"name": bank["name"], "name_en": bank.get("name_en"), "tail": source["tail"]}}


def existing_account_channels():
    """Bundled statement providers that may attach to an existing account."""
    return [row for row in read_channel_definitions().get("channels") or []
            if row.get("bind_existing") and row.get("kind") == "file"]


def supported_channels():
    """The client-facing bundled catalogue, independent of account instances."""
    return [
        {**{k: c.get(k) for k in ("id", "name", "region", "kind", "source",
                                  "ext", "needs", "slots", "creds", "howto")},
         **{k: c[k] for k in ("name_en", "source_en", "group", "group_en") if c.get(k)},
         **({"needs": [*(c.get("needs") or []), c["funding_field"]]} if c.get("funding_field") else {}),
         "role": role(c),
         "instance_mode": instance_mode(c),
         "enriches": c.get("enriches"),
         "multi": is_multi(c)}
        for c in _read_channel_file().get("channels") or [] if not c.get("bind_existing")]
