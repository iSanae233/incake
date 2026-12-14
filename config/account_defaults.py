"""Platform counterpart/measurement declarations, never customer instances or facts."""
from core.account_dates import TECHNICAL_OPEN

ROWS=(
 ('Equity:Opening-Balances','期初权益','开账净投入'),
 ('Equity:FXTranslation','外币折算对冲','技术对冲'),
 ('Assets:FixedAssets:Cost','固定资产','原值'),
 ('Assets:FixedAssets:AccumDep','累计折旧','累计折旧'),
 ('Income:FairValueChange','公允价值变动损益','公允价值变动损益'),
 ('Income:FXGainLoss','汇兑损益','汇兑损益'),
 ('Income:Uncategorized','待分类收入','待分类收入'),
 ('Income:CN:Salary','工资收入','境内工资'),
 ('Income:HK:Salary','工资收入','境外工资'),
 ('Income:HK:Interest','投资收益','存款利息'),
 ('Income:HK:Dividends','投资收益','股票股利'),
 ('Income:HK:CashRebate','其他收入','银行返现'),
 ('Income:Invest:Staking','投资收益','质押与 Earn 收益'),
 ('Income:TransfersIn','其他收入','他人转入'),
 ('Income:CN:RedPacket','其他收入','红包收入'),
 ('Income:CN:GroupPayment','其他收入','群收款收入'),
 ('Expenses:Uncategorized','待分类支出','待分类支出'),
 ('Expenses:Food','生活费用','餐饮'),
 ('Expenses:Groceries','生活费用','商超便利'),
 ('Expenses:Shopping','生活费用','网购百货'),
 ('Expenses:Transport','生活费用','交通出行'),
 ('Expenses:Utilities','生活费用','通讯缴费'),
 ('Expenses:Medical','生活费用','医疗'),
 ('Expenses:Subscriptions','文教娱乐','订阅与数字服务'),
 ('Expenses:Education','文教娱乐','学习'),
 ('Expenses:Entertainment','文教娱乐','文娱'),
 ('Expenses:Travel','文教娱乐','旅行住宿'),
 ('Expenses:TransfersOut','社交往来','转给他人'),
 ('Expenses:Social:RedPacket','社交往来','发红包'),
 ('Expenses:Social:FamilyCard','社交往来','亲属卡'),
 ('Expenses:Social:GroupPayment','社交往来','群收款支出'),
 ('Expenses:Invest:Fees','金融与投资费用','券商佣金'),
 ('Expenses:Depreciation','折旧费用','折旧费用'),
)


def declarations(currencies):
    from core.domain.accounting_policy import base_of

    measured={'Equity:FXTranslation','Assets:FixedAssets:Cost','Assets:FixedAssets:AccumDep',
         'Income:FairValueChange','Income:FXGainLoss','Expenses:Depreciation'}
    return [dict(account=account,currencies=[base_of(currencies)] if account in measured else list(currencies),
                 cn_l1=l1,cn_l2=l2,date=TECHNICAL_OPEN,technical_open=True)
            for account,l1,l2 in ROWS]
