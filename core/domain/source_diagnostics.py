"""Shared product summaries over collected source diagnostics."""
from core.contracts.source_formats import SOURCE_ALIPAY_BILL, SOURCE_WECHAT_BILL, WECHATHK_SHOTS


def window_notice(st):
    ""
    n = st["other_month_txns"]
    if not n and not st["other_month_records"]:
        return ""
    if n and not st["kept_txns"] and st.get("source") != "api":
        return (f"这份账单里没有一笔交易属于 {st['month']}（{n} 笔都在其他月份），"
                "可能传错了月份，请核对后重新上传")
    if n:
        months = "、".join(f"{k} {v} 笔"
                           for k, v in st["other_month_by_month"].items())
        return (f"本份账单含 {n} 笔其他月份交易（{months}），已按月归档忽略")
    return (f"本份账单含 {st['other_month_records']} 条其他月份的余额或价格记录，"
            "已按月归档忽略")


def alipayhk_summary(report):
    if report.get("blocking"):
        return report["notice"]
    c = report.get("counts", {})
    return (f"AlipayHK 核对：已关联 {c.get('matched', 0)} 笔，"
            f"金额不同 {c.get('amount_conflict', 0)} 笔，"
            f"退款待到账 {c.get('refund_pending', 0)} 笔，"
            f"未配对或多候选 {sum(c.get(k, 0) for k in ('wallet_unmatched', 'bank_unmatched', 'ambiguous', 'merchant_conflict'))} 笔；"
            "现金按已核实付款账户的金额和到账日期入账")


def enrichment_summary(rep):
    """给人看的一行（提取日志 stderr / 编排器阶段行共用）。"""
    sources = rep.get("sources") or {}
    parts = []
    shot = sources.get(WECHATHK_SHOTS)
    if shot:
        if shot.get("status") == "ocr_unavailable":
            parts.append(f"微信香港截图读不了：{shot.get('detail')}（不影响账单入账）")
        else:
            parts.append(
                f"微信香港截图：识别出 {shot.get('in_month', 0)} 条本月交易（去重后），"
                f"贴上 {shot.get('matched', 0)} 条，未配对 {shot.get('unmatched', 0)} 条"
                + (f"；另有 {shot['other_month']} 条其他月份读数，其中 {shot.get('prior_month_refunds', 0)} 条退款作历史辅助"
                   if shot.get("other_month") else ""))
    for kind,label in ((SOURCE_WECHAT_BILL,"微信账单"),(SOURCE_ALIPAY_BILL,"支付宝订单")):
        wallet = sources.get(kind)
        if not wallet:
            continue
        if wallet.get("target_month_unresolved"):
            parts.append(
                f"{label}辅助描述：无法确定目标月份，"
                f"{wallet.get('unscoped_wallet', 0)} 条钱包记录未参与匹配")
        else:
            parts.append(
                f"{label}辅助描述：唯一匹配 {wallet.get('matched', 0)} 条，"
                f"歧义 {wallet.get('ambiguous', 0)} 条，未匹配 {wallet.get('unmatched', 0)} 条，"
                f"参与匹配的钱包记录 {wallet.get('wallet_rows', 0)} 条"
                + (f"（其中 {wallet['prior_month_wallet']} 条为上月末交易）"
                   if wallet.get("prior_month_wallet") else "")
                + (f"；另有 {wallet['other_month_wallet']} 条其他月份记录已忽略"
                   if wallet.get("other_month_wallet") else ""))
    return "；".join(parts)
