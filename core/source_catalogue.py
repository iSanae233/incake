"""Assemble source instances, selection status and current identification facts."""
from core.contracts.period import correction_month
from core.application.ports.source_reads import SourceReads
from pathlib import Path
from core.application import channel_catalogue as channels
from core import source_rules, source_upload_state, n26_binding
from core.contracts.source_evidence import API_FILES, _id, digest
from core.contracts.source_formats import WISE_STATEMENT_CHANNEL
from core.source_input_snapshot import COMMUNITY_PREFIX, community_inputs


def _source_inputs(root, month, row, *, reads, credential_fingerprint):
    inputs = reads.input_fingerprints(root, month, row)
    if row.get("community_csv") and row["files"]:
        inputs.update(community_inputs(root, month, row["files"]))
        summary = row.get("_statement_summary") or {}
        if (COMMUNITY_PREFIX + row["id"] not in inputs or len(row["files"]) != 1
                or not summary.get("file_sha256") or summary["file_sha256"] != inputs.get(row["files"][0])):
            row["disabled_reason"] = "无法核实 CSV 原件或账户绑定，请重新核对。"
    if row["channel_id"] == n26_binding.CHANNEL and row["files"]:
        binding = n26_binding.get_binding(root)
        if binding:
            inputs["@n26-account"] = digest([binding["account_id"], binding["account"], binding["start_month"]])
    if row["kind"] == "online" and not (row["channel_id"] == "wise" and row["files"]):
        fingerprint = credential_fingerprint(root, month, row["channel_id"])
        if fingerprint is not None:
            inputs["@credential"] = fingerprint
    return inputs


def catalogue(root, month, *, identify_workspace, reads: SourceReads):
    ""
    from core import account_identity
    from core.application import extraction_versions as extract_versions
    from core.application import account_source_selection as account_sources
    root = Path(root)
    correction_month(month)
    state = source_upload_state.state(root, month, reads=reads)
    registered = account_identity.generate(root)
    index, index_digest, attempts = reads.committed_recognition(root, month)
    successes = index["sources"] if index else {}
    configs = reads.config_fingerprints(root)
    from core.community_statements import retained_versions
    versions = retained_versions(root, month, extract_versions.current_versions())
    rows = {}
    targets = {}

    def add(channel, account_id, kind, name, files=(), slot=None, required=True, disabled=None):
        identity = _id(channel, account_id, kind, slot if account_id is None else None)
        if identity not in rows:
            rows[identity] = dict(id=identity, channel_id=channel, account_id=account_id, kind=kind,
                                  label=name, files=[], required_for_close=required, disabled_reason=disabled)
        rows[identity]["files"].extend(name for name in files if name not in rows[identity]["files"])
        return identity

    for row in state["channels"]:
        key = add(row["id"], row.get("account_id"), "file", row["name"],
                  [row["file"]["name"]] if row.get("file") else [], row.get("slot"))
        if row.get("community_csv"):
            rows[key].update(community_csv=True, format_id=row["format_id"],
                             _statement_summary=row.get("statement_summary"))
        targets[row["target"]] = key
        targets[Path(row["target"]).with_suffix(".csv").name] = key
    wise_statements = []
    for row in state["enrichment"]:
        files = [f["name"] for f in row["files"]]
        if row["id"] == WISE_STATEMENT_CHANNEL:
            wise_statements = files
        else:
            add(row["id"], None, "supplement", row["name"], files, required=False)
    assets = account_sources.valid_assets(root)
    by_instance = account_identity.index_by_instance(registered)
    for asset in assets:
        channel = asset["channel"]
        if channel not in API_FILES:
            continue
        account = by_instance.get(account_sources.instance_key(asset)) or {}
        if account.get("status") in ("closed", "deleted"):
            continue
        add(channel, account.get("id"), "online", asset.get("label") or channels.by_id(channel)["name"])
    wise_sources = [row for row in rows.values() if row["channel_id"] == "wise"]
    if len(wise_sources) == 1:
        wise_sources[0]["files"].extend(wise_statements)

    # Legacy canonical uploads remain addressable without inventing an instance.
    for item in state["unknown"]:
        name = item["name"]
        if item.get('statement_error'):
            key = add('unknown', None, 'file', name, [name], name, disabled=item['reason'])
            rows[key]['_statement_error'] = item['reason']
            continue
        wallet = channels.wallet_filename(name)
        owner, slot = channels.owner_of(name)
        if wallet and wallet["month"] == month:
            key = _id(wallet["channel"], wallet["account_id"], "file")
            if key in rows:
                rows[key]["files"].append(name)
                continue
        if not owner and name.lower().endswith(".csv"):
            for extension in (".pdf", ".xlsx"):
                owner, slot = channels.owner_of(name[:-4] + extension)
                if owner:
                    break
        if owner and owner.get("bind_existing"):
            add("unknown", None, "file", name, [name], name, required=False,
                disabled="这份文件不属于本月绑定的 CSV 账单。" if owner.get("community_csv") else
                         "这份文件不属于本月绑定的 N26 月结单。")
            continue
        if owner and channels.filename_month(name) == month and not wallet:
            matched = targets.get(name)
            if matched:
                rows[matched]["files"].append(name)
            else:
                add(owner["id"], None, "file", owner["name"], [name], slot)
            continue
        add("unknown", None, "file", name, [name], name, required=False, disabled=item["reason"])

    for identity, saved in successes.items():
        if identity not in rows:
            row = dict(saved["descriptor"])
            rows[identity] = {**row, "files": [], "required_for_close": False,
                              "disabled_reason": "该在线来源已停用。" if row["kind"] == "online" else None}
    legacy = {}
    legacy_digest = None
    legacy_recognition_inputs = reads.legacy_recognition(root, month) if index is None else None
    if legacy_recognition_inputs is not None:
        aggregate, legacy_digest, old_inputs, sections = legacy_recognition_inputs
        old_manifest = extract_versions.read_manifest(aggregate) or {}
        legacy_versions = retained_versions(root, month, versions, names={name for _, name in sections})
        by_file = {name: key for key, row in rows.items() if row["channel_id"] != "unknown" for name in row["files"]}
        by_online = {API_FILES[row["channel_id"]]: key for key, row in rows.items() if row["kind"] == "online"}
        for _, name in sections:
            key = by_file.get(name) or targets.get(name) or by_online.get(name)
            if key is None:
                owner, slot = channels.owner_of(name)
                if owner and channels.filename_month(name) == month and not channels.wallet_filename(name):
                    if owner.get("community_csv"):
                        _, account_id, _ = channels.statement_identity(name)
                        key = add(owner["id"], account_id, "file", owner["name"], required=False)
                        rows[key].update(community_csv=True, format_id=owner["format_id"])
                    elif owner["id"] == WISE_STATEMENT_CHANNEL:
                        key = by_online.get(API_FILES["wise"])
                    else:
                        kind = "supplement" if channels.is_enrichment(owner) else "file"
                        key = add(owner["id"], None, kind, owner["name"], slot=slot, required=False)
            if key:
                legacy.setdefault(key, []).append(name)
    # Imported wallet instances are checked by uploads. An orphaned canonical
    # file must not enter the source cache under a legacy channel key.
    for row in rows.values():
        row["files"].sort()
        identity = row["id"]
        old = successes.get(identity)
        previous_files = legacy.get(identity, [])
        inputs = _source_inputs(root, month, row, reads=reads, credential_fingerprint=reads.credential_fingerprint)
        if row.get("community_csv") and row["files"] and not versions.get(row["channel_id"]):
            row["disabled_reason"] = "无法核实 CSV 读取规则，请检查账单格式。"
        selected_versions = versions
        if row.get('community_csv'):
            if previous_files:
                selected_versions = legacy_versions
            elif old:
                selected_versions = retained_versions(root, month, versions, account_id=row['account_id'])
        row.update(source_rules.source_status(row, old, inputs, configs, selected_versions,
                   previous_files, old_inputs if previous_files else {},
                   old_manifest if previous_files else {}, attempts.get(identity)))
    result = sorted(rows.values(), key=lambda row: (row["kind"], row["channel_id"], row["id"]))
    pointer = index_digest if index is not None else legacy_digest
    revision = digest([identify_workspace(root), month, result, pointer,
                       extract_versions.catalogue_versions(versions, result)])
    return result, revision, index
