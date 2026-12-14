"""The shared rule for account declarations and ledger mutations."""


from core.contracts.errors import DeleteError


def require_not_deleted(account, deleted):
    """Disallow any new use of an account that was permanently deleted."""
    if account in deleted:
        raise DeleteError(
            f"账户已删除，不能再启用或改动：{account}。"
            "删除是不可撤销的——要再用同一家银行/交易所，请新建一个账户。",
            "account")



def count_accounts(instance_keys, declared_owners, declarations, gone):
    manual = {row["account"] for row in declarations
              if row["account"] not in gone and row["account"] not in declared_owners}
    return len(instance_keys) + len(manual)


def require_another_account(count):
    if count <= 1:
        raise DeleteError(
            "这是最后一个账户，不能删——账本至少要保留一个账户。", "account")


def covered_accounts(journal):
    if journal is None:
        return frozenset()
    return frozenset([journal["plan"]["account"], *(
        step["account"] for step in journal["steps"] if step.get("account")
    )])


def journal_view(j):
    """给人看的「上次删到一半」。`None` 进 `None` 出。"""
    if not j:
        return None
    done = [s for s in j["steps"] if s["state"] == "done"]
    left = [s for s in j["steps"] if s["state"] != "done"]
    return {
        "account": j["plan"]["account"],
        "display": j["plan"]["display"],
        "scope": j["plan"]["scope"],
        "token": j["token"],
        "date": j["date"],
        "started_at": j["started_at"],
        "done": [s["what"] for s in done],
        "pending": [s["what"] for s in left],
        "steps": [{k: s.get(k) for k in ("id", "what", "state", "detail")}
                  for s in j["steps"]],
        "detail": (f"上一次删「{j['plan']['display']}」没做完"
                   f"（{j['started_at']} 发起：{len(done)} 步已完成，"
                   f"{len(left)} 步没做完：{'、'.join(s['what'] for s in left)}）。"
                   "带同一枚令牌再确认一次就从没做完的那步接着删——"
                   "已完成的步骤不会重做。"),
    }
