""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.adapters.account_declaration_file import ManualCounterWriter
from core.adapters.root_binding import FileRootBinding
from core.adapters.root_lock import locked_workspace
from core.application.account_booking import BookingError, link_counterparty
from core.composition.ledger_queries import queries
from core.composition.publication import guard
from core.contracts.errors import CorrectionError, WalletError


def main():
    parser = argparse.ArgumentParser(description="按明确确认的科目编号登记同一往来对象")
    parser.add_argument("--root", required=True)
    parser.add_argument("--primary-account", required=True)
    parser.add_argument("--legacy-account", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--apply", action="store_true", help="保存关联，省略则只核对输入")
    args = parser.parse_args()
    try:
        root = FileRootBinding().fresh_root(args.root).path
        if not (root / "main.bean").is_file():
            raise BookingError("请选择已有的账本位置")
        with locked_workspace(root):
            guard.require(root, write=args.apply, settle_stale=False)
            result = link_counterparty(root, {
                "primary_account": args.primary_account,
                "legacy_account": args.legacy_account,
                "name": args.name,
            }, policy_files=queries.report_files.policy_files, writer=ManualCounterWriter(root), apply=args.apply)
    except (BookingError, CorrectionError, WalletError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
