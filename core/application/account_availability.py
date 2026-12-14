"""Accounts eligible for manual booking in the requested ledger and date."""
from core.account_declarations import list_accounts
from core.adapters.account_deletion_file import deleted_accounts, load_deleted
from core.application import account_source_selection as sources
from core.domain.account_retirement import count_accounts, require_another_account, require_not_deleted
from core.domain.account_vocabulary import BS_CASH_L1, credit_product, is_fvadj, ordinary_counter_group


def retired_account_records(root):
    return load_deleted(root)


def retired_accounts(root):
    return deleted_accounts(root)


def live_accounts(root, *, as_of=None):
    """Resolve asset and liability declarations at the transaction date."""
    gone = retired_accounts(root)
    when = as_of
    declared = list_accounts(root)
    inactive = set()
    if when and any(row['account'].startswith(('Assets:Managed:', 'Liabilities:Managed:')) for row in declared):
        from core.application.managed_accounts import active_on, records
        inactive = {r['account'] for r in records(root) if not active_on(r, when)}
    return [a for a in declared
            if ((a['date']<=str(when) and (not a['closed_date'] or str(when)<a['closed_date']))
                if when else not a['closed']) and a["account"] not in gone
            and a["account"] not in inactive and a["root"] in ("Assets", "Liabilities")]


def funding_accounts(root, *, as_of=None):
    """Cash and credit choices for a new daily entry, independent of history."""
    source_accounts = {account for asset in sources.valid_assets(root) for account in sources.asset_accounts(asset)}
    return [row for row in live_accounts(root, as_of=as_of) if _funding_role(row, source_accounts)]


def _funding_role(row, source_accounts):
    account = row["account"]
    if row.get("technical") or row.get("measured_position") or is_fvadj(account):
        return False
    if row["root"] == "Assets":


        return (not ordinary_counter_group(account, row["cn_l1"])
                and (not row["cn_l1"] or row["cn_l1"] in BS_CASH_L1))
    return credit_product(row, source_owned=account in source_accounts)



def guard_not_last_account(root):
    gone = retired_accounts(root)
    assets = sources.valid_assets(root)
    instances = {sources.instance_key(asset) for asset in assets}
    owned = {account for asset in assets for account in sources.asset_accounts(asset)}
    require_another_account(count_accounts(instances, owned, list_accounts(root), gone))



def guard_not_deleted(root, account):
    require_not_deleted(account, retired_accounts(root))
