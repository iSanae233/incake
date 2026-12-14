"""Cash flow categories and their daily chart presentation."""
from decimal import Decimal
from core.chart_geometry import sankey
from core.domain.daily_activity import (
    DailyIncomeStatement, NONCASH_INCOME_GROUPS, NONCASH_EXPENSE_GROUPS, income_statement,
)


# 桑基节点/流按类目发**语义 token 名**（F-21 token 化；分配规则原文见
# docs/api-contract.md SankeyGeom 一节，摘要如下）：
# - cat-6 按 theme.css 的既定用途留给「其他」——"其他收入"/"其他支出"共用；
# - "工资收入"（唯一稳定现金流入）与"结余留存"（收支相抵后留下的部分）
#   两头都是「好消息」，同发 pos——图两端遥相呼应，读的时候不需要图例；
# - "投资净回收"（源）/"投资净投入"（汇）是同一条投资资金往返的两个方向，
#   同发 cat-3，视觉上把这条线在图两侧连起来；
# - "新增借款"（源）/"偿还借款"（汇）同理是同一条负债资金的往返，同发
#   warn——新增负债与偿还负债都是需要多看一眼的信号，比普通类目更显眼；
# - 其余（动用存量资金/生活费用/文教娱乐）各领一个未占用的 cat 位，
#   不携带正负含义，纯类目区分。
# 找不到的类目名回落 cat-6（同「其他」语义，不新起一个「未知」概念）。
SANKEY_SRC_COLORS = {"工资收入": "pos", "其他收入": "cat-6",
                     "动用存量资金": "cat-5", "投资净回收": "cat-3",
                     "新增借款": "warn"}
SANKEY_SINK_COLORS = {"生活费用": "cat-1", "文教娱乐": "cat-4",
                      "其他支出": "cat-6", "偿还借款": "warn",
                      "投资净投入": "cat-3", "结余留存": "pos"}


def cash_flow_totals(isd, cf, *, signed_categories=False):
    if not isinstance(isd,DailyIncomeStatement):
        raise TypeError('Cash Sankey requires the shared daily cash projection')
    src, other_in = [], Decimal("0")
    for g in isd.income:
        if g.name in NONCASH_INCOME_GROUPS or g.cny <= 0:
            continue
        if g.name == "工资收入":
            src.append(["工资收入", g.cny])
        else:
            other_in += g.cny
    if other_in > 0:
        src.append(["其他收入", other_in])
    sinks, other_out = [], Decimal("0")
    for g in isd.expense:
        if g.name == "折旧费用" or g.cny <= 0:
            continue
        if g.name in ("生活费用", "文教娱乐"):
            sinks.append([g.name, g.cny])
        else:
            other_out += g.cny
    if other_out > 0:
        sinks.append(["其他支出", other_out])
    if signed_categories:
        refunds=-sum((g.cny for g in isd.expense if g.cny<0),Decimal(0))
        returned=-sum((g.cny for g in isd.income if g.cny<0),Decimal(0))
        if refunds:src.append(['退回支出',refunds])
        if returned:sinks.append(['收入退回',returned])
    cf_map = {r.label: r.cny for r in cf.rows}
    fin = cf_map.get("筹资活动现金流量净额", Decimal("0"))
    inv = cf_map.get("投资活动现金流量净额", Decimal("0"))
    if fin < 0:
        sinks.append(["偿还借款", -fin])
    elif fin > 0:
        src.append(["新增借款", fin])
    if inv < 0:
        sinks.append(["投资净投入", -inv])
    elif inv > 0:
        src.append(["投资净回收", inv])
    gap_v = sum(v for _, v in src) - sum(v for _, v in sinks)
    if gap_v > 0:
        sinks.append(["结余留存", gap_v])
    elif gap_v < 0:
        src.append(["动用存量资金", -gap_v])
    src.sort(key=lambda x: -x[1])
    sinks.sort(key=lambda x: -x[1])
    return src, sinks


def build_sankey_data(isd, cf, *, signed_categories=False):
    src, sinks = cash_flow_totals(isd, cf, signed_categories=signed_categories)
    return sankey(
        [(g, v, SANKEY_SRC_COLORS.get(g, "cat-6")) for g, v in src],
        [(g, v, SANKEY_SINK_COLORS.get(g, "cat-6")) for g, v in sinks],
    )
