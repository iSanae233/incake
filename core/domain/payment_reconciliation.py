"""Project payment reconciliation issues from explicit source reports."""


def _wallet_issue(item):
    """Older reports placed the transaction identity only inside the evidence."""
    issue = dict(item)
    evidence = item.get("evidence") or {}
    facts = [evidence[side] for side in ("bank", "wallet") if evidence.get(side)]
    if len(facts) == 1:
        for key in ("date", "amount", "currency", "account"):
            if facts[0].get(key) is not None:
                issue.setdefault(key, facts[0][key])
    return issue


def build(wallet_report=None,hk_report=None):
    issues=[_wallet_issue(i) for i in (wallet_report or {}).get("issues") or []]
    groups = list((wallet_report or {}).get("groups") or [])
    # Older reports retain HK screenshot failures only under sources. Project
    # those exact facts without attributing date/amount peers to a bank row.
    shots = (wallet_report or {}).get("sources", {}).get("wechathk_shots", {})
    if not any(item.get("source") == "wechathk_shots" for item in issues):
        for item in shots.get("unmatched_items") or []:
            fact = item.get("wallet") or {
                "date": item.get("date"), "amount": item.get("amount"),
                "currency": "HKD", "merchant": "", "narration": "", "account": None,
                "source": {"file": item.get("ref") or "", "line": None}}
            reason = item.get("reason") or "no_candidate"
            issues.append({"source": "wechathk_shots",
                "status": "ambiguous" if reason == "ambiguous" else "unmatched",
                "code": reason, "group_id": None,
                **{key: fact.get(key) for key in ("date", "amount", "currency", "account")},
                "detail": "微信香港截图存在多个银行候选，不能自动关联" if reason == "ambiguous" else
                          "微信香港截图尚未找到唯一银行凭证，请核对原件",
                "evidence": {"wallet": fact}})
        for item in shots.get("unmatched_banks") or []:
            fact = item["bank"]
            reason = item.get("reason") or "no_candidate"
            issues.append({"source": "wechathk_shots",
                "status": "ambiguous" if reason == "ambiguous" else
                          "missing_evidence" if reason == "history_error" else "unmatched",
                "code": reason, "group_id": None,
                **{key: fact.get(key) for key in ("date", "amount", "currency", "account")},
                "detail": "微信香港银行资金尚无唯一截图凭证，请核对原件",
                "evidence": {"bank": fact}})
    hk=hk_report or {}
    for item in hk.get("items") or []:
        if item.get("status") in ("matched","matched_refund"):
            continue
        if not item.get("needs_confirmation"):
            continue
        fact=item.get("bank") or item.get("wallet") or {}
        status=item.get("status") or "unmatched"
        normalized=("missing_evidence" if status in ('parse_failed', 'funding_pending') else
                    "amount_conflict" if status=="amount_conflict" else "ambiguous" if "ambiguous" in status else "unmatched")
        evidence = {k:item[k] for k in ("bank","wallet") if k in item}
        evidence.update(item.get("evidence") or {})
        issues.append({"source":"alipayhk","status":normalized,"code":item.get("code") or status,
            **{k:item[k] for k in ('account_id','account_name') if k in item},
            **{k:item[k] for k in ("coverage", "required_evidence", "counts") if k in item},
            "group_id":None,"date":fact.get("date"),"account":fact.get("account"),
            "amount":fact.get("amount"),"currency":fact.get("currency"),
            "detail":item.get('detail') or "支付记录与银行凭证需要核对，请查看原交易证据",
            "evidence":evidence})
    blocking=bool(hk.get("blocking") or (wallet_report or {}).get("blocking"))
    if hk.get("blocking") and not any(i.get('status') in ('parse_failed', 'ambiguous') and i.get('account_id')
                                        for i in hk.get('items') or []):
        issues.append({"source":"alipayhk","status":"missing_evidence","group_id":None,
                       "detail":hk.get("notice") or "支付记录缺少必要资金凭证，请补充后重新识别"})
    for source,summary in (wallet_report or {}).get("sources",{}).items():
        # Only a same-source wallet fact with the corresponding status covers
        # a wallet row. Bank-only issues describe a different missing fact.
        covered={"unmatched_wallet":0,"ambiguous_wallet":0,"history_errors":0}
        for item in (wallet_report or {}).get("issues") or []:
            if item.get("source") != source:
                continue
            status=item.get("status")
            if status == "missing_evidence" and item.get("code") == "history_error":
                covered["history_errors"] += 1
            elif (item.get("evidence") or {}).get("wallet"):
                key={"missing_evidence":"unmatched_wallet",
                     "unmatched":"unmatched_wallet",
                     "ambiguous":"ambiguous_wallet"}.get(status)
                if key:
                    covered[key] += 1
        history=summary.get("history_errors") or 0
        history_count=len(history) if isinstance(history,(list,tuple)) else history
        counts={k:max(0,(summary.get(k) or 0)-covered[k])
                for k in ("unmatched_wallet","ambiguous_wallet")}
        counts["history_errors"]=max(0,history_count-covered["history_errors"])
        if counts["unmatched_wallet"] or counts["ambiguous_wallet"]:
            issues.append({"source":source,"status":"missing_evidence","group_id":None,
                "detail":"部分支付说明没有唯一资金凭证，原记录保留，请核对日期、资金来源及原件",
                "counts":{k:counts[k] for k in ("unmatched_wallet","ambiguous_wallet")}})
        if counts["history_errors"]:
            issues.append({"source":source,"status":"missing_evidence","code":"history_error","group_id":None,
                "detail":"历史支付凭证读取存在错误，请核对历史原件后重新识别",
                "counts":{"history_errors":counts["history_errors"]}})
    ran=wallet_report is not None or hk_report is not None
    return {"status":"blocked" if blocking else "attention" if issues else "ok" if ran else "not_run",
            "blocking":blocking,"issues":issues,"groups":groups,"counts":{"issues":len(issues),"groups":len(groups)},
            "detail":"请补充必要凭证后重新识别" if blocking else "存在需要核对的支付记录" if issues else None,
            "actions":["upload","extract"] if blocking else ["inspect_evidence"] if issues else []}
