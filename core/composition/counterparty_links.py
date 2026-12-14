""
from hashlib import sha256
from secrets import compare_digest

from core.adapters.account_declaration_file import ManualCounterWriter
from core.adapters.storage_atomic import AtomicReplaceError
from core.application.account_availability import retired_accounts
from core.application.account_booking import BookingError, link_counterparty
from core.composition.publication import guard
from core.contracts.errors import CorrectionError
from core.domain.account_vocabulary import historical_counterparty_leaf
from core.review_inputs import account_catalog


def options(root, *, queries):
    guard.require(root, write=False, settle_stale=False)
    rows = account_catalog(root, policy_files=queries.report_files.policy_files)
    retired = retired_accounts(root)
    primaries, historical = [], []
    for row in rows.values():
        account = row["account"]
        if not row.get("counter_origin") or account in retired:
            continue
        option = {"account": account, "label": row["counter_label"]}
        if row["root"] == "Assets" and row["available"] and not row.get("counterparty_primary"):
            primaries.append(option)
        if historical_counterparty_leaf(row) and not row.get("counterparty_primary"):
            historical.append(option)
    return {"primary_accounts": primaries, "historical_accounts": historical}


def command(root, payload, *, queries):
    if not isinstance(payload, dict) or set(payload) - {"primary_account", "legacy_account", "preview_revision"}:
        raise BookingError("请选择往来主科目和历史科目。", "primary_account")
    apply = "preview_revision" in payload
    submitted = payload.get("preview_revision")
    if apply and not (isinstance(submitted, str) and submitted.isascii() and len(submitted) == 64):
        raise CorrectionError("请重新核对拟关联的科目。", "preview_revision", "counterparty_link_stale", 409)
    fields = {key: payload.get(key) for key in ("primary_account", "legacy_account")}
    # The accounts HTTP boundary holds the workspace lock for preview and save.
    guard.require(root, write=apply, settle_stale=False)
    try:
        writer = ManualCounterWriter(root)
        policy_files = queries.report_files.policy_files
        plan = link_counterparty(root, fields, policy_files=policy_files, writer=writer)
        rows = account_catalog(root, policy_files=policy_files)
        if fields["legacy_account"] in retired_accounts(root):
            raise BookingError("已删除的科目不能建立新的往来关联。", "legacy_account")
        revision = sha256(b"\0".join([queries.scopes.root_key(root).encode(),
                                     plan["account"].encode(), plan["linked_account"].encode(),
                                     writer.previous])).hexdigest()
        if apply:
            if not compare_digest(submitted, revision):
                raise CorrectionError("科目登记已变化，请重新核对后保存。", "preview_revision", "counterparty_link_stale", 409)
            return link_counterparty(root, fields, policy_files=policy_files, writer=writer, apply=True)
    except AtomicReplaceError as exc:
        if exc.published is not False:
            raise CorrectionError("关联结果尚未核实，请重新读取这两个明细。", "primary_account",
                                  "counterparty_link_unverified", 409) from exc
        raise CorrectionError("当前环境无法保留科目文件权限，关联尚未保存。", "primary_account",
                              "counterparty_link_write_unavailable", 409) from exc
    except OSError as exc:
        raise CorrectionError("科目登记暂时不可读，请重试。", "primary_account",
                              "counterparty_link_read_unavailable", 409) from exc
    return {**plan, "revision": revision,
            "primary_label": rows[plan["account"]]["counter_label"],
            "legacy_label": rows[plan["linked_account"]]["counter_label"]}
