"""Names shared by account-record readers and their dedicated writers."""
from pathlib import Path


REGISTRY_NAME = "accounts-registry.yaml"
DELETED_FILE = "deleted-accounts.yaml"
DECLARATIONS_FILE = "accounts.bean"
WALLET_CREATE_JOURNAL = "config/.wallet-create-journal.json"


def registry_path(root):
    return Path(root) / "config" / REGISTRY_NAME


def deleted_path(root):
    return Path(root) / "config" / DELETED_FILE


def declarations_path(root):
    return Path(root) / DECLARATIONS_FILE


def setup_path(root):
    return Path(root) / "config" / "setup.yaml"
