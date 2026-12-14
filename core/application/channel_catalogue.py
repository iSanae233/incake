"""Query the bundled source definitions for the settings and account use cases."""
from core.adapters.channel_catalogue_file import read_channel_definitions
from core.contracts.channel_schema import (
    MONTH_RE, MULTIPLE_WALLETS, ROLE_ENRICHMENT, ROLE_SOURCE, channel_for_filename,
    filename_month, instance_mode, is_enrichment, is_multi, role, select_channel, target_name, wallet_target, statement_target, statement_identity,
)
from core.contracts.source_formats import wallet_filename


def by_id(identifier):
    return select_channel(read_channel_definitions(), identifier)



def owner_of(name):
    return channel_for_filename(read_channel_definitions(), name)


def enrichment_channels():
    document = read_channel_definitions()
    return [row for row in document.get("channels") or [] if is_enrichment(row)]


def api_channels():
    """Return the bundled metadata for credential-backed sources."""
    document = read_channel_definitions()
    return [row for row in document.get("channels") or [] if row.get("kind") == "api"]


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
        for c in read_channel_definitions().get("channels") or [] if not c.get("bind_existing")]
