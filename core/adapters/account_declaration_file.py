"""Read one ledger's account declaration bytes for the existing parser."""
from pathlib import Path

from core import read_context
from core.contracts.account_declaration_rows import account_rows, directory_names
from core.contracts.account_record_paths import declarations_path


def read_declarations(root):
    path = declarations_path(root)
    if read_context.path_kind(path) == "missing":
        return None
    return path, read_context.file_bytes(path)



def read_declaration_text(root, staged_path=None):
    path = Path(staged_path) if staged_path else declarations_path(root)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def list_accounts(root):
    return account_rows(read_declarations(root))


def account_names(root):
    return directory_names(read_declarations(root))


class ManualCounterWriter:
    """Publish only the observed chart, while the manual command owns its physical root."""
    def __init__(self, root):
        self.path = declarations_path(root)
        if self.path.resolve() != self.path:
            raise ValueError("科目文件不属于当前账本")
        self.previous = self.path.read_bytes()

    def replace(self, path, data):
        import os
        from core.adapters.storage_atomic import replace_bytes
        from core.contracts.errors import CorrectionError

        if path != self.path or path.resolve() != path or path.read_bytes() != self.previous:
            raise CorrectionError("科目登记已有变动，请刷新后重试。", code="accounts_changed", status=409)
        replace_bytes(path, data, mode_policy="preserve-posix" if os.name == "posix" else "legacy-temp")
