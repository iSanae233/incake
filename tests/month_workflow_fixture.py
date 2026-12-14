""





from pathlib import Path
from core import setup

MONTH = "2026-08"


def seed_root(root):
    root = Path(root)
    folder = root / "imports" / MONTH
    folder.mkdir(parents=True)
    setup.save(root, [{"channel": "wise"}])
    (root / "config/policy.yaml").write_text("currencies: [CNY]\nfunctional_currency: CNY\n", encoding="utf-8")
    (root / "accounts.bean").write_text(
        '2026-01-01 open Assets:CN:BOC CNY\n  cn_l1: "银行存款"\n'
        '2026-01-01 open Assets:CN:WeChat:Main CNY\n  cn_l1: "其他货币资金"\n'
        '2026-01-01 open Expenses:Food CNY\n  cn_l1: "生活费用"\n'
        '2026-01-01 open Expenses:Uncategorized CNY\n  cn_l1: "待分类支出"\n', encoding="utf-8")
    (root / "main.bean").write_text('include "accounts.bean"\n', encoding="utf-8")
    return folder


def wechat_bytes(amount="11.00", *, extra=False):
    text = (
        "微信支付账单明细,,,,,,,,,,\n"
        "起始时间：[2026-08-01 00:00:00] 终止时间：[2026-08-31 23:59:59]\n"
        "----------------------微信支付账单明细列表----------------------,,,,,,,,,,\n"
        "交易时间,交易类型,交易对方,商品,收/支,金额(元),支付方式,当前状态,交易单号,商户单号,备注\n"
        f"2026-08-02 12:00:00,商户消费,Sample Shop,Synthetic WeChat,支出,¥{amount},零钱,支付成功,8001,9001,/\n")
    if extra:
        text += "2026-08-03 12:00:00,商户消费,Second Shop,New native transaction,支出,¥7.00,零钱,支付成功,8002,9002,/\n"
    return text.encode("utf-8")


def wechat_statement(path, amount):
    Path(path).write_bytes(wechat_bytes(amount))
