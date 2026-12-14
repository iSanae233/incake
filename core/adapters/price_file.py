"""Observe and replace the prices file under the verified workspace lock."""
import os
from pathlib import Path

from core import read_context
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import is_held
from core.adapters.storage_atomic import replace_bytes
from core.contracts.errors import CorrectionError


def _prices_path(root):
    path = Path(root) / "prices.bean"
    if path.is_symlink():
        raise CorrectionError("行情文件绑定异常，请核对账本文件。", code="prices_changed", status=409)
    return path


def read_prices(root):
    try:
        return _prices_path(root).read_bytes()
    except FileNotFoundError:
        return None


def acquisition_quotes(root):
    """Read the formal quote file as an observed acquisition dependency."""
    from core.prices_refresh import parse_existing

    try:
        data = read_context.file_bytes(_prices_path(root))
    except FileNotFoundError:
        return {}
    return parse_existing(data.decode('utf-8-sig'))


def _reviews_path(root):
    path = Path(root) / "evidence" / "market-quote-reviews.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise CorrectionError("行情复核资料绑定异常。", code="prices_changed", status=409)
    return path


def read_reviews(root):
    from core.adapters.json_files import read_json
    return read_json(_reviews_path(root), default={})


def save_reviews_locked(root, previous, updated):
    if not is_held(FileRootBinding().fresh_root(root).identity):
        raise CorrectionError("行情复核缺少当前账本写锁。", code="prices_write_unowned", status=409)
    if read_reviews(root) != previous:
        raise CorrectionError("待复核行情已有变化，请重新读取。", code="market_quote_stale", status=409)
    if updated != previous:
        from core.adapters.json_files import atomic_json
        atomic_json(_reviews_path(root), updated)


def replace_prices_locked(root, previous, updated):
    binding = FileRootBinding().fresh_root(root)
    path = Path(binding.path) / "prices.bean"
    if not is_held(binding.identity):
        raise CorrectionError("行情写入缺少当前账本的写锁。", code="prices_write_unowned", status=409)
    if read_prices(binding.path) != previous:
        raise CorrectionError("行情文件已有变化，请重新取价。", code="prices_changed", status=409)
    if updated != previous:
        replace_bytes(path, updated, sharing_attempts=5,
                      mode_policy="preserve-posix" if os.name == "posix" else "legacy-temp")
