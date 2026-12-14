"""Presentation vocabulary shared by report reads and workbook renderers."""
from datetime import date


LOCALES = ("zh-CN", "en")
FULL_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
MONTHS = tuple(name[:3] for name in FULL_MONTHS)
TABLES_EN = {
    "bs": "Balance Sheet", "is": "Income Statement", "cf": "Cash Flow Statement",
    "equity": "Statement of Changes in Equity", "journal": "General Journal",
    "registers": "Registers and Notes", "balances": "Account Balances", "rates": "Reference Exchange Rates",
}
GROUP_EN = {
    "资产": "Assets", "负债": "Liabilities", "所有者权益": "Equity", "权益": "Equity",
    "流动资产": "Current assets", "非流动资产": "Non-current assets", "待核分类资产": "Assets pending classification",
    "流动负债": "Current liabilities", "非流动负债": "Non-current liabilities",
    "待核分类负债": "Liabilities pending classification",
    "分类列示舍入核对": "Classification rounding check", "资产负债核对": "Balance sheet check",
    "货币资金": "Cash and cash equivalents", "银行存款": "Bank deposits", "其他货币资金": "Other cash balances",
    "库存现金": "Cash on hand", "交易性金融资产": "Financial assets held for trading",
    "其他应收款": "Other receivables", "预付账款": "Prepayments", "固定资产": "Property, plant and equipment",
    "累计折旧": "Accumulated depreciation", "减：累计折旧": "Less: accumulated depreciation", "无形资产": "Intangible assets",
    "其他资产": "Other assets", "其他应付款": "Other payables", "长期借款": "Long-term borrowings",
    "其他负债": "Other liabilities", "期初权益": "Opening equity", "外币折算对冲": "Foreign currency translation offset",
    "收入": "Income", "费用": "Expenses", "工资收入": "Employment income", "投资收益": "Investment income",
    "公允价值变动损益": "Fair value gains and losses", "汇兑损益": "Foreign exchange gains and losses",
    "其他收入": "Other income", "待分类收入": "Uncategorized income", "生活费用": "Living expenses",
    "文教娱乐": "Education, culture and recreation", "社交往来": "Social expenses",
    "金融与投资费用": "Finance and investment expenses", "折旧费用": "Depreciation expense",
    "待分类支出": "Uncategorized expenses", "本期净利润": "Profit or loss for the period",
    "期初现金及等价物": "Cash and cash equivalents at the beginning of the period",
    "经营活动现金流量净额": "Net cash from operating activities", "投资活动现金流量净额": "Net cash from investing activities",
    "筹资活动现金流量净额": "Net cash from financing activities", "现金内部划转与换汇现金流量净额": "Net internal cash transfers and currency exchanges",
    "其他（权益等）现金流量净额": "Net cash from other activities",
    "现金净变动": "Net change in cash", "汇率变动对现金及现金等价物的影响": "Effect of exchange rate changes on cash and cash equivalents",
    "期末现金及等价物": "Cash and cash equivalents at the end of the period", "（核对：账面期末）": "Check against closing book balance",
    "期初所有者权益": "Opening equity", "实际所有者投入": "Owner contributions", "实际所有者提取": "Owner withdrawals",
    "期初余额补记": "Opening balance supplements", "直接权益变动（性质待说明）": "Direct equity movements pending explanation",
    "历史损益换算差异（更正前口径）": "Historical profit or loss translation difference (before correction)",
    "列示舍入差异（非账务变动）": "Presentation rounding difference",
    "变动后的核对末值": "Expected closing equity", "期末所有者权益": "Closing equity",
    "未解释核对差额": "Unexplained reconciliation difference",
    "法币余额": "Fiat balance", "成本": "Cost", "公允价值变动": "Fair value adjustment", "余额": "Balance",
    "分类部分": "Classified portion", "原值": "Cost", "公允价值调整": "Fair value adjustment",
    "法币余额（按账面成本币）": "Fiat balance in booked cost currency", "未分类": "Unclassified", "流动": "Current", "非流动": "Non-current", "待核分类": "Pending classification",
}
POLICY_LABELS = {
    "functional_currency": "Functional currency", "currencies": "Reporting currencies",
    "fixed_assets.treatment": "Treatment of fixed asset purchases", "fixed_assets.capitalize_min": "Capitalization threshold",
    "fixed_assets.capitalize_sources": "Expense accounts used to identify asset purchases",
    "fixed_assets.cost_account": "Fixed asset cost account", "fixed_assets.method": "Default depreciation method",
    "fixed_assets.life_months": "Default useful life", "fixed_assets.residual_rate": "Default residual value rate",
    "fixed_assets.start": "Start of depreciation", "fixed_assets.rounding": "Depreciation rounding",
    "fx.method": "Foreign currency translation method", "fx.base_month": "Foreign exchange opening period",
    "fx.first_month": "First foreign exchange posting period", "fx.pnl_account": "Foreign exchange profit or loss account",
    "fx.technical_equity": "Foreign exchange revaluation offset account",
    "fair_value.first_month": "First fair value measurement period", "fair_value.pnl_account": "Fair value profit or loss account",
    "fair_value.unit_cost": "Holdings measured at quoted prices", "fair_value.snapshot": "Holdings measured at net asset value",
    "fair_value.snapshot_window_days": "Net asset value observation window", "fair_value.cost_method": "Investment cost method",
    "crypto.measurement": "Crypto asset measurement", "audit.coverage_window_days": "Reconciliation observation window",
    "crypto.staking.recognize": "Recognition of staking income", "crypto.staking.gross_presentation": "Gross presentation of staking activity",
    "crypto.staking.income_account": "Staking income account", "crypto.staking.fee_account": "Staking fee account",
    "crypto.staking.ledger_types": "Staking ledger event types", "matching.merge": "Matching and merge rules",
    "audit.tolerance": "Reconciliation tolerance", "audit.allow_negative": "Negative balances allowed in reconciliation",
    "invest.benchmark": "Investment benchmark",
}
POLICY_VALUES = {
    "straight_line": "Straight-line", "double_declining": "Double-declining balance", "next_month": "Starting in the month after acquisition",
    "same_month": "Starting in the month of acquisition", "weighted_average": "Weighted average", "fifo": "First in, first out (FIFO)",
    "capitalize": "Eligible purchases are capitalized and depreciated", "expense": "Purchases are expensed as incurred",
    "fair_value": "Fair value through profit or loss", "cost": "Cost model", "full_revaluation": "Full revaluation",
    "年限平均法（直线法）": "Straight-line", "双倍余额递减法": "Double-declining balance", "加权平均法": "Weighted average",
    "先进先出法": "First in, first out (FIFO)", "是": "Yes", "否": "No", "未设置": "Not set",
}


def table_title(key, original, locale):
    return TABLES_EN.get(key, original) if locale == "en" else original


def group_title(label):
    return GROUP_EN.get(label, label)


def period_title(month, *, full=False):
    names = FULL_MONTHS if full else MONTHS
    return f"{names[int(month[5:7]) - 1]} {month[:4]}"


def cutoff_title(value):
    day = date.fromisoformat(value)
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def bilingual(locale, chinese, english):
    return english if locale == "en" else chinese


def requested_locale(args, error):
    value = args.get("locale")
    if (hasattr(args, "getlist") and len(args.getlist("locale")) > 1) or value is not None and value not in LOCALES:
        raise error("Choose English (en) or Simplified Chinese (zh-CN).", field="locale")
    return value or "zh-CN"
