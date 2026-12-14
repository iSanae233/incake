"""Apply the selected ledger's depreciation schedule to a bounded period."""
import calendar
import datetime
import json
import re
from pathlib import Path

from core.domain import policy_rules as policy


def _genesis_floor(changes):
    ""





    try:
        g = (changes.get("genesis") or {}).get("month")
        if g:
            return datetime.date(int(g[:4]), int(g[5:7]), 1)
    except Exception:
        pass
    return None


def _horizon(through):
    """期次上界的三种写法归一：None → 今天；`YYYY-MM` → 该月月末；date 原样。"""
    if through is None:
        return datetime.date.today()
    if isinstance(through, datetime.date):
        return through
    m = str(through).strip()
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", m):
        raise ValueError(f"折旧截止月应为 YYYY-MM，收到 {m!r}")
    y, mo = int(m[:4]), int(m[5:7])
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def run(root, through=None, *, files):
    """按数据根生成 `<root>/ledger/depreciation.bean`，返回分录条数。

    `root=None` → 模块级 `ROOT`（= 进程启动时的 LEDGER_ROOT），与 CLI 逐字节
    同结果。政策与变更时间线一律**按 root 现读**（`pol=` / `path=`）——不读
    `config.policy` 的模块级 `_PATH`，那是进程启动时那个工作区的（坑 51）。

    `through`：期次上界（`datetime.date` 或 `YYYY-MM` 字符串，后者按月末解）。
    `None` → 今天。**结账链必须显式给**，见模块文档串：不给就等于让「今天
    是几号」决定账本里有几期折旧，结一个旧月会顺手把后面几个月的折旧写进去。
    """
    root = Path(root)
    pol, changes = files.policy_files.pair(root)

    items = files.assets(root)
    horizon = _horizon(through)
    floor = _genesis_floor(changes)
    entries = []

    for it in items:
        sched = policy.depreciation_schedule(it, pol=pol, changes=changes)
        n = sched["life_months"]
        for k, d, amt in sched["periods"]:
            if d > horizon:
                break
            if floor and d < floor:
                continue
            entries.append((d, sched["name"], k, n, amt, sched["ccy"], it.get("id")))

    entries.sort(key=lambda e: (e[0], e[1]))

    lines = [
        ";; 本文件由 scripts/depreciate.py 自动生成，勿手改",
        ";; 台账见 config/durables.yaml（直线法，购置次月起提）",
        ";; 折旧口径见 config/policy.yaml 的 fixed_assets 段",
        "",
    ]
    months = {d.strftime("%Y-%m") for d, *_, asset_id in entries if asset_id}
    issued = files.issued_depreciation_ids(root, months)
    for d, name, k, n, amt, ccy, asset_id in entries:
        narration = json.dumps(f"{name} 第{k}/{n}期", ensure_ascii=False)
        lines.append(f'{d.isoformat()} * "折旧" {narration} #dep-auto')
        previous = issued.get(d.strftime("%Y-%m"))
        if asset_id and (previous is None or (d, asset_id) in previous):
            lines.append("  durable_id: " + json.dumps(asset_id, ensure_ascii=False))
        lines += [
            f"  Expenses:Depreciation      {amt} {ccy}",
            "  Assets:FixedAssets:AccumDep",
            "",
        ]

    # Reuse the existing archived measurement output rather than adding an
    # independent mutable register or a second publication path.
    from core.journal.core.data import Transaction
    from core.account_declarations import list_accounts
    from core.domain import prepayments

    if any(row["account"] == prepayments.ACCOUNT for row in list_accounts(root)):
        recorded, _ = files.ledger(root, tolerate_balance=True)
        scheduled = []
        for txn in recorded:
            if isinstance(txn, Transaction):
                scheduled.extend((day, index, amount, reg) for day, index, amount, reg
                                 in prepayments.releases(txn, horizon) if not floor or day >= floor)
        for day, index, amount, reg in sorted(scheduled, key=lambda row: (
                row[0], row[3]["source_month"], row[3]["source_item"], row[1])):
            lines += [
                f'{day.isoformat()} * "预付服务摊销" "第{index}/{reg["months"]}期" #{prepayments.EXPENSE_TAG}',
                f'  prepaid_source: "{reg["source_month"]}/{reg["source_item"]}"',
                f'  {reg["expense_account"]}  {amount} {reg["currency"]}',
                f'  {prepayments.ACCOUNT}  {amount.copy_negate()} {reg["currency"]}',
                "",
            ]
        print(f"预付摊销分录 {len(scheduled)} 条")

    out = files.depreciation(root, "\n".join(lines))
    print(f"折旧分录 {len(entries)} 条")
    # 路径属调试级（任务日志两级，见 core/runs.py「日志两级」）
    from core.contracts.run_logging import debug_lines
    print(debug_lines(f"折旧分录 → {out}"))
    return len(entries)
