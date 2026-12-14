"""Project the planned effect of permanent account retirement from collected facts."""
from decimal import Decimal


def _display(row):
    """一个科目给人看的名字。中文名优先，实在没有才退回科目名。"""
    return row.get("cn_l2") or row.get("cn_l1") or row["account"]


def _merged_balance(rows):
    """整个账户上还剩多少钱（按币种合计）。

    **闸门不看这个数**：一个科目 +18、另一个 −18 合起来是零，可两个科目
    都还没清干净。闸走 `_blocked()` 的逐科目判定，这里只是给人看的一行。
    """
    tot = {}
    for r in rows:
        for c, v in r["balance"].items():
            tot[c] = tot.get(c, Decimal("0")) + Decimal(v)
    return {c: str(v) for c, v in sorted(tot.items()) if v != 0}


def _blocked(rows):
    ""




    bad = [r for r in rows if r["balance_gate"] and r["balance"]]
    if not bad:
        return None
    parts = []
    for r in bad:
        shown = "、".join(f"{v} {c}" for c, v in sorted(r["balance"].items()))
        parts.append(f"{_display(r)}（{r['account']}）还有 {shown}")
    return ("这个账户上还有钱没有着落，不能删：" + "；".join(parts) + "。"
            "现实里剪卡之前得先把钱转走——请先把余额转到别的账户、"
            "或者把最后一笔账记完，让它归零，再回来删。")


def _single_notes(mode, blocked, months, entries):
    """手工科目的影响说明。**空清单也要有话说**——空白会被读成「没查」。"""
    if blocked:
        return [blocked]
    if mode == "drop":
        return ["这个账户从来没有记过账，没有需要保留的历史。",
                "删除后科目声明会被彻底摘掉，账户列表里不再有它。",
                "删除不可撤销。想再用同一家，请新建一个账户。"]
    return [f"历史全部保留：{len(months)} 个月、共 {entries} 笔交易照原样留在账上，"
            "已经出过的报表一个字都不会变。",
            "从删除日起不再记它的账，账户列表里不再有它。",
            "删除不可撤销，也不能重新启用。想再用同一家，请新建一个账户。"]


def _group_notes(inst, rows, cred, blocked):
    """账户级的影响说明：整个账户会发生什么，逐科目摊开。

    删除的单位是账户，所以说明也必须以账户为单位——只说「要删
    Assets:CN:Alipay」而不提余额宝、不提勾选、不提凭据，就是让用户在
    不知情的前提下按下不可撤销的按钮。
    """
    if blocked:
        return [blocked]
    out = [f"要删的是账户「{inst['label']}」。"
           f"账本里它展开成 {len(rows)} 个科目，逐个交代如下："]
    for r in rows:
        left = "、".join(f"{v} {c}" for c, v in sorted(r["balance"].items()))
        money = f"余额 {left}" if left else "余额已清零"
        if r["mode"] == "drop":
            tail = "从来没记过账，科目声明会被彻底摘掉"
        else:
            tail = (f"{len(r['months'])} 个月、共 {r['entries']} 笔交易"
                    "照原样留在账上，从删除日起不再记它的账")
        out.append(f"· {_display(r)}（{r['account']}）：{money}，{tail}")
    out.append("资产来源里这个账户的勾选会取消——以后不再收它的账单，"
               "「本月还差什么」里也不会再有它。")
    if cred:
        out.append(f"已保存的{cred['name']}凭据会一并删除。"
                   if cred["present"] else
                   f"{cred['name']}的凭据本来就没配，没有可删的。")
    out.append("历史交易、历史报表、历史序时账一个字都不会变——"
               "已经收到的账单原始件也照旧留着。")
    out.append("删除不可撤销，也不能重新启用。想再用同一家，请新建一个账户。")
    return out
