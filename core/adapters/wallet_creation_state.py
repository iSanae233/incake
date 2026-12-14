"""Observe the persisted wallet-creation interruption marker."""
from pathlib import Path

from core.contracts.account_record_paths import WALLET_CREATE_JOURNAL
from core.contracts.errors import WalletError


def assert_ready(root):
    """Require explicit wallet recovery before consuming an unfinished account."""
    if (Path(root) / WALLET_CREATE_JOURNAL).exists():
        raise WalletError("账户操作尚未完成，请重试添加以恢复后再继续", "account_id", 409)
