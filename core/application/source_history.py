""
import hashlib
import json

from core.adapters.alipayhk_history_files import (
    prior_legacy_wallet_paths,
    prior_wallet_instance_paths,
    wallet_evidence_accounts,
    wallet_history_digests,
)
from core.contracts import importer_versions


def alipayhk_dependencies(root, month, *, source_reads):
    """Bind the source's observed history to the real account choices and versions."""
    release = importer_versions.snapshot()
    from core.application import channel_catalogue, account_source_selection
    providers = [c["id"] for c in channel_catalogue.read_channel_definitions()["channels"]
                 if c.get("bank_funding")]
    versions = json.dumps({key: release.get(key) for key in ("alipayhk_reconcile", "alipayhk", *providers)},
                          sort_keys=True)
    result = {"@alipayhk/versions": hashlib.sha256(versions.encode()).hexdigest()}
    if root and month:
        from core import wallet_catalogue

        paths = prior_wallet_instance_paths(root, month)
        evidence_ids = wallet_evidence_accounts(root, month, paths)
        wallets = [asset for asset in wallet_catalogue.instances(root)
                   if asset["account_id"] in evidence_ids
                   or wallet_catalogue.applies_to_month(root, asset, month)]
        if wallets or paths:
            result["@wallet/versions"] = hashlib.sha256(str(release["wallet_instances"]).encode()).hexdigest()
            semantic = sorted((asset["account_id"], asset["channel"], asset.get("funding_account_id"),
                               asset.get("funding_sub_account")) for asset in wallets)
            result["@wallet/sources"] = hashlib.sha256(json.dumps(semantic).encode()).hexdigest()
            result.update(wallet_history_digests(root, paths))
    # Use the same instance mapping as config.config, without derive()'s card
    # lookup into auto-written accounts.bean. Rules learned during confirmation
    # must not invalidate extraction and send users around an endless loop.
    assets = source_reads.source_assets(root)
    funding = sorted((asset['channel'], account_source_selection.asset_accounts(asset)) for asset in assets
                     if (channel_catalogue.by_id(asset['channel']) or {}).get('bank_funding')
                     or asset["channel"] == "alipayhk")
    semantic = json.dumps(funding, sort_keys=True)
    result["@alipayhk/funding"] = hashlib.sha256(semantic.encode()).hexdigest()
    result.update(wallet_history_digests(root, prior_legacy_wallet_paths(root, month), prefix="@alipayhk/"))
    from core.wallet_funding import dependencies
    result.update(dependencies(root, month))
    return result



def enrichment_dependencies(root, month, *, source_reads):
    """Bind prior statements and screenshot evidence to today's account roles."""
    from core.wallet_funding import dependencies
    return {**source_reads.enrichment_dependencies(root, month), **dependencies(root, month)}
