"""IBKR Flex 报文与日记账的衔接。仅调用 ibflex (MIT) 的公开接口。

配对、定价与分录由本工程独立实现，未复制第三方导入器的代码。
Types、parser、CashAction 和 PriceLookup 也是合成报文测试的替换点。
"""
from bisect import bisect_right
from decimal import Decimal
import re

from ibflex import Types, parser
from ibflex.enums import CashAction

from core.journal.core import data

__all__ = ["Types", "parser", "CashAction", "PriceLookup", "per_share"]

_PER_SHARE = re.compile(r" (\d+\.\d+) PER SHARE")


def per_share(description):
    """保持 Flex 的每股金额原文，区分同日同标的不同派息。"""
    match = _PER_SHARE.search(description or "")
    return match[1] if match else None


class PriceLookup:
    """非普通股息使用入账日或此前最近的基础币报价，不引用未来价格。"""

    def __init__(self, entries, base):
        self.base = base
        self._rates = {}
        self._has_prices = False
        for item in entries or ():
            if not isinstance(item, data.Price):
                continue
            self._has_prices = True
            source, target = item.currency, item.amount.currency
            rate = item.amount.number
            if source == base and rate:
                source, target = target, source
                rate = Decimal(1) / rate
            if target == base:
                self._rates.setdefault(source, {})[item.date] = rate
        self._days = {currency: sorted(quotes) for currency, quotes in self._rates.items()}

    def fetchPrice(self, currency, day):
        if currency == self.base:
            return None
        # 旧格式仅在整份账簿无报价时标注 @ 1；有报价但缺该日汇率时留空。
        days = self._days.get(currency, ())
        index = bisect_right(days, day)
        rate = None if self._has_prices else Decimal(1)
        if index:
            rate = self._rates[currency][days[index - 1]]
        return data.Amount(rate, self.base)
