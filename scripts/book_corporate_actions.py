""



































import argparse
import os
import sys
from decimal import Decimal
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
if str(CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(CODE_ROOT))

from core.application import corporate_action_posting as posting_service
from core.contracts import operation_paths
from core import corporate_actions as ca
from core import workspaces
from core.composition.ledger_queries import queries  # noqa: E402

#: 专段标记（**唯一定义处**，同 core/blocks.AUTO_MARK_IN 的理由）
def data_root():
    """数据根：LEDGER_ROOT 优先，否则注册表登记的主账本。"""
    env = os.environ.get("LEDGER_ROOT")
    if env:
        return Path(env)
    return Path(workspaces.main_root(CODE_ROOT))


def plan_month(root, month, symbols=None, splits=None):
    from config.policy import currencies_of
    from scripts import fetch_prices

    entries = queries.load(root).entries
    return posting_service.plan(entries, tuple(currencies_of(root) or ("CNY",)), month,
                                set(fetch_prices.equity_symbols(root)), symbols, splits, fetch_prices.collect_splits)


def post_plan(root, month, symbols, expected):
    from core.application.execution_context import bind_execution
    from core.adapters.root_binding import FileRootBinding
    from core.composition.month_posting import FileMonthPosting

    roots = FileRootBinding()
    context = bind_execution(root, CODE_ROOT, month, "apply", roots=roots)
    posting = FileMonthPosting(context.root, month, roots=roots)
    return posting_service.post(context, expected, posting=posting,
                                has_issued=queries.month_reads.has_issued, list_months=queries.month_reads.known_months,pending_apply_months=queries.pending_apply_months,
                                plan_again=lambda events: plan_month(context.root, month, symbols, events))


def main(argv=None):
    ap = argparse.ArgumentParser(description="机读公司行动（拆股/并股）入账")
    ap.add_argument("month", help="YYYY-MM")
    ap.add_argument("--apply", action="store_true", help="落盘（缺省干跑）")
    ap.add_argument("--symbol", action="append", default=None,
                    help="只处理这些标的（可重复）")
    args = ap.parse_args(argv)

    root = data_root()
    month = args.month
    if len(month) != 7 or month[4] != "-":
        print(f"月份格式应为 YYYY-MM：{month!r}", file=sys.stderr)
        return 2
    print(f"数据根 {root}")

    if queries.month_reads.is_closed(root, month):
        print(f"{month} 已结账：往已结账月插公司行动分录要走「重结」纪律"
              f"（政策变更/重述那一套：留痕 + 重出报表 + 归档新版本），"
              f"本脚本不偷改已结账月。", file=sys.stderr)
        return 3

    res = plan_month(root, month, symbols=set(args.symbol or []) or None)
    for sym, why in res["skipped"]:
        print(f"跳过 {sym}：{why}", file=sys.stderr)
    if not res["actions"]:
        print(f"{month} 未机读到任何公司行动（或无对应持仓），无分录可产出")
        return 0

    for a in res["actions"]:
        ratio = ca.split_event(a["symbol"], a["on"], a["numerator"],
                               a["denominator"]).ratio_text
        old = sum((r["qty"] for r in a["lots"]), Decimal(0))
        print(f"  {a['symbol']} {a['on']} {ratio}："
              f"{len(a['lots'])} 个批次、共 {old} 股 → "
              f"{old * a['numerator'] / a['denominator']} 股")
    print("\n" + res["text"])

    if not args.apply:
        print("（干跑：未写入任何文件。加 --apply 落盘）")
        return 0

    from core.contracts.errors import CorrectionError
    try:
        status, included = post_plan(root, month, set(args.symbol or []) or None, res)
    except CorrectionError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    print(f"已写入 {operation_paths.month_file(root, month)}（{status}）"
          f"{'，main.bean 补 include' if included else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
