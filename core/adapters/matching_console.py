"""Render the matching findings selected by either a monthly run or the standalone CLI."""
from decimal import Decimal


def render(report, focus=""):
    """把 `matching.findings()` 的结构化体检报告渲染成控制台文案。

    与迁移前 `main()` 里那套 print 语句逐字节同文案——只是数据来源从
    「现场算」换成了「读 findings() 传来的 YAML-safe 记录」。
    """
    for note in report["notes"]:
        print(note)

    for acct in report["accounts"]:
        name = acct["account"]
        if focus and focus not in name:
            continue

        if not acct["bill_side"]:
            summary = "，".join(
                f"{c} {Decimal(v):+,.2f}" for c, v in acct["book_flows"].items()
            )
            print(f"\n== {name} ==\n  无账单侧数据（API 渠道/未导出），"
                  f"账本月流量：{summary or '无'}")
            continue

        print(f"\n== {name} ==")
        for c, flow in acct["ccy_flows"].items():
            mark = "✓" if flow["match"] else "✗ 有缺口"
            print(f"  月流量 {c}: 账单 {Decimal(flow['bill']): ,.2f} vs "
                  f"账本 {Decimal(flow['book']): ,.2f}  {mark}")

        mismatch = acct["serial_mismatch"]
        if mismatch:
            print(f"  同流水号金额不一致（{len(mismatch)} 笔；"
                  f"组合支付按实扣调整属正常）：")
            for item in mismatch:
                rb, rk = item["bill"], item["ledger"]
                print(f"    {rb['date']} 账单 {rb['amount']} → 账本 {rk['amount']}  "
                      f"{rb['narration']}")

        bill_only = acct["bill_only"]
        if bill_only:
            print(f"  账单有·账本无（{len(bill_only)} 笔，疑似漏并账）：")
            for rec in bill_only:
                print(f"    {rec['date']} {rec['amount']}  {rec['narration']}  "
                      f"[{rec['src']}]")

        ledger_only = acct["ledger_only"]
        if ledger_only:
            print(f"  账本有·账单无（{len(ledger_only)} 笔；"
                  f"#prebooked/手工补录属正常）：")
            for rec in ledger_only:
                tag = f" {rec['tags']}" if rec["tags"] else ""
                print(f"    {rec['date']} {rec['amount']}  {rec['narration']}{tag}")

        if not bill_only and not ledger_only and not mismatch:
            print("  逐笔全部对上 ✓")
