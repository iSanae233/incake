"""Observe uploaded bytes and the precise rules/evidence consumed by that month."""
import hashlib

from core.application.source_history import alipayhk_dependencies, enrichment_dependencies
from core.application.source_observations import uploaded_source_snapshot
from core.contracts.source_formats import TRANSIENT_SOURCE_SUFFIXES as _TRANSIENT_SUFFIXES
from core.contracts.month_files import EXTRACT_TRAILER_HEAD
from core.contracts.source_evidence import _id


COMMUNITY_PREFIX = "@community_csv/"


def community_inputs(root, month, names):
    """Pin only the account/format actually used by each original, never a whole registry."""
    from core.application.channel_catalogue import statement_identity

    result = {}
    for name in names:
        if not name.startswith("csv_"):
            continue
        identity = statement_identity(name)
        if not identity or identity[2] != month or name != '-'.join(identity) + '.csv':
            continue
        from core.community_statements import input_revision
        provider, account_id, _ = identity
        revision = input_revision(root, month, provider, account_id)
        if revision:
            result[COMMUNITY_PREFIX + _id(provider, account_id, "file")] = revision
    return result


def input_snapshot(root, month, *, source_reads):
    """`imports/<月>/` 里**识别会读到的**账单资料 `{文件名: sha256}`。

    口径与上传清单（`core/uploads._visible_files`）一致：点开头的（上传清单
    `.uploads.yaml`）、凭据类扩展名（含识别时临时激活的 API 凭据副本）、
    上传中途的临时件一律不算。辅助单据（截图）**算**：它改写识别结果里的
    商户名，换一张截图就是识别输入变了。在线渠道（Wise/IBKR/Kraken）每次
    识别现取，不进快照。
    """
    from core.wise_original_currency import input_dependencies
    return _input_snapshot(root,month,input_dependencies,source_reads=source_reads)


def review_input_snapshot(root,month,*, source_reads):
    """Bind review to Wise evidence bytes even when its economic data is invalid.

    Financial extraction/approval continues to use strict input_snapshot(). The
    review read only needs a revision, so a broken Wise pool must not hide an
    unrelated same-currency record. Other source dependencies stay identical.
    """
    from core.wise_original_currency import observed_input_dependencies

    revision = source_reads.index_fingerprint(root, month)
    if revision is not None:
        uploads = uploaded_source_snapshot(root, month, observe=True, source_reads=source_reads)
        return {**uploads, **community_inputs(root, month, uploads), "@source-extraction": revision}
    return _input_snapshot(root, month, observed_input_dependencies, observe_csv=True, observe_uploads=True, source_reads=source_reads)


def _observed_input_snapshot(root, month, *, source_reads):
    from core.wise_original_currency import input_dependencies

    return _input_snapshot(root, month, input_dependencies, observe_csv=True, source_reads=source_reads)


def _input_snapshot(root, month, wise_dependencies, *, observe_csv=False, observe_uploads=False, source_reads):
    from core import approved_financial_facts, dividend_tax, investment_sources, wise_funding

    financial_dependencies = {**approved_financial_facts.input_dependencies(root, month, read_approved=source_reads.approved_document),
                              **dividend_tax.input_dependencies(root, month)}
    funding = wise_funding.input_dependencies(root, month, observe_csv=observe_csv, source_reads=source_reads)
    out = uploaded_source_snapshot(root,month,observe=observe_uploads,source_reads=source_reads)
    from core.application.channel_catalogue import owner_of
    from core.wallet_funding import source_dependencies, dependencies
    providers = set()
    for name in out:
        owner, _ = owner_of(name)
        if not owner and name.endswith(".csv"):
            owner, _ = owner_of(name[:-4]+".pdf")
        if owner:
            providers.add(owner["id"])
    out.update(community_inputs(root, month, out))
    uses_hk, uses_wallets = source_dependencies(providers)
    if uses_hk:
        out.update(alipayhk_dependencies(root, month, source_reads=source_reads))
    if uses_wallets:
        out.update(enrichment_dependencies(root, month, source_reads=source_reads))
    out.update(dependencies(root, month))
    out.update(wise_dependencies(root,month))
    out.update(funding)
    out.update(investment_sources.input_dependencies(root, month, source_reads=source_reads))
    out.update(financial_dependencies)
    return out


def dependency_snapshot(root, month, index, *, source_reads):
    """Only compare dependencies consumed by this aggregate's sources."""
    from core import approved_financial_facts, dividend_tax, investment_sources
    channels_used = {g["channel"] for record in index["sources"].values() for g in record["groups"]}
    result = approved_financial_facts.input_dependencies(root, month, read_approved=source_reads.approved_document)
    if "n26" in channels_used:
        from core import n26_link_records
        from core.contracts.source_evidence import digest
        from core.n26_reconciliation import authored_dependencies
        result.update(authored_dependencies(root, month, reads=source_reads))
        choices = n26_link_records.document(root, month)["choices"]
        if choices:
            result["@n26/transfer-links"] = digest(choices)
    if "za_invest" in channels_used:
        result.update(investment_sources.input_dependencies(root, month, source_reads=source_reads))
    if "ibkr" in channels_used:
        result.update(dividend_tax.input_dependencies(root, month))
    if "wise" in channels_used:
        from core import wise_funding, wise_original_currency

        result.update(wise_original_currency.input_dependencies(root, month))
        result.update(wise_funding.input_dependencies(root, month, include_csv=False, source_reads=source_reads))
    if index.get("uses_alipayhk"):
        result.update(alipayhk_dependencies(root, month, source_reads=source_reads))
    if index.get("uses_enrichment"):
        result.update(enrichment_dependencies(root, month, source_reads=source_reads))
    return result


def dependencies_changed(root, month, index, *, source_reads):
    """Read-only comparison shared by status, completeness and the workflow."""
    if index is None:
        return False
    try:
        observed = dependency_snapshot(root, month, index, source_reads=source_reads)
        accepted = index.get("dependencies", {})
        if observed == accepted:
            return False
        key = "@investment_sources/" + month
        changed = {name for name in observed.keys() | accepted.keys() if observed.get(name) != accepted.get(name)}
        return changed != {key} or not investment_dependency_current(root, month, accepted.get(key), source_reads=source_reads)
    except (ValueError, OSError, RuntimeError):
        return True


def investment_dependency_current(root, month, accepted, *, source_reads):
    from core.adapters.investment_evidence import adopted_reward_dependencies_current

    try:
        return adopted_reward_dependencies_current(root, month, accepted, source_reads=source_reads)
    except (ValueError, OSError):
        return False


def inputs_digest(snap):
    blob = "\n".join(f"{k}\t{v}" for k, v in sorted((snap or {}).items()))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def format_extract_trailer(snap, extract_digest):
    """提取产物尾部的输入快照（纯注释，beancount 整行忽略）。"""
    lines = ["", EXTRACT_TRAILER_HEAD,
             f";; extract-inputs: v1 {inputs_digest(snap)}"]
    lines += [f";;   {k}  {v}" for k, v in sorted((snap or {}).items())]
    lines.append(f";; extract-digest: v1 {extract_digest}")
    return "\n".join(lines) + "\n"
