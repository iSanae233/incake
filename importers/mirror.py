"""镜像去重的公共逻辑。

规则（按币种定取舍）：
- 人民币卡绑卡消费：钱包账单为主（信息全），银行流水侧靠 narration 黑名单丢弃
- 港币卡绑卡消费（跨币种，如微信 CNY → 汇丰实扣 HKD）：银行结单为主（金额真），
  钱包侧在这里丢弃
"""

import sys


def statement_cash(config, account):
    # A standalone legacy importer may lack a ledger declaration.
    return (config or {}).get("statement_cash", {}).get(account, account.startswith("Assets:HK:"))


def drop_hk_card_entries(entries, config=None):
    """仅保留钱包可独立证明的资金流水"""
    kept = []
    for e in entries:
        acc = e.postings[0].account
        if statement_cash(config, acc):
            print(
                f"[跨币种镜像] 丢弃钱包侧 {e.date} {e.payee or ''} {e.narration}"
                f" {e.postings[0].units} <- {acc}（以银行结单为准）",
                file=sys.stderr,
            )
            continue
        kept.append(e)
    return kept
