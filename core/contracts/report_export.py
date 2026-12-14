"""Supported report tables, workbook order and export request errors."""

TABLES = {
    "bs": ("资产负债表", "bs"),
    "is": ("利润表", "is"),
    "cf": ("现金流量表", "cf"),
    "journal": ("序时账", "journal"),
    "registers": ("台账与附注", None),
    "equity": ("所有者权益变动表", None),
    "balances": ("科目余额表", None),
    "rates": ("汇率参考", None),
}


TABLE_ORDER = ("bs", "is", "cf", "journal", "registers", "equity", "balances", "rates")


REGISTER_SHEETS = ("固定资产台账", "投资与加密资产台账", "口径说明",
                   "会计政策变更")


class ExportError(ValueError):
    """请求形状不合法 / 落盘路径不可写。`field` 指向出错的载荷字段。

    `status` 区分两类：400 = 请求本身错（可改载荷重试），
    404 = 指的那个月不存在或从来没有过数据（改载荷也没用，得先去结账）。
    """

    def __init__(self, msg, field=None, status=400, options=None):
        super().__init__(msg)
        self.field = field
        self.status = status
        self.options = options
