""











































from core.contracts import queue_identity
from core.domain.source_diagnostics import enrichment_summary as summary_line
from core.contracts.source_formats import SOURCE_ALIPAY_BILL, SOURCE_WECHAT_BILL
from core.domain import review_decisions
from core.adapters import review_queue_file

from core.matching_facts import ENRICHED_FROM_META, ENRICH_REF_META

import json
import hashlib
import os
import re
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from importers import PAYEE_RAW_META
from importers import wechathk_shots as shots_mod

from importers.wechathk_shots import read_shots
from importers.wallet_evidence_history import input_dependencies
from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["enrich"]



#: 退款条目（「退款-」前缀、`+HK$`）与卡上存入行的日期容差：卡上日期 ≥ 截图
#: 日期且滞后 0–`REFUND_LAG_DAYS` 天（退款到卡有在途时间；支出没有）
REFUND_LAG_DAYS = 7

REPORT_ENV = "LEDGER_ENRICH_REPORT"

#: 贴合留痕的两个 meta 键（契约字段，见 docs/api-contract.md「辅助单据」）
#: `enriched_from` 的取值：微信香港截图
SOURCE_WECHATHK_SHOT = "wechathk_shot"


def _wallet_kind(entry):
    meta=entry.meta or {}
    if meta.get("alipayhk_status") or meta.get("enriched_from")=="wechathk_shot":
        return None
    # Explicit bank authorization text, including reversal suffixes. Amount
    # and date never distinguish an authorization from an ordinary payment.
    if re.match(r"^\s*ADD\s+CARD\s*-\s*WECHAT\s+PAY\b", entry.narration or "", re.I):
        return None
    text=f"{entry.narration or ''} {entry.payee or ''}"
    if HK_PAYMENT.search(entry.narration or "") or re.search(
            r"\balipay\s*(?:hk|hong\s*kong)\b|支付宝香港|支付寶香港", text, re.I):
        return None
    if re.search(r"(?<![A-Z0-9])(?:WEIXIN|WECHAT|TENPAY)(?![A-Z0-9])|微信|财付通",text,re.I):
        return SOURCE_WECHAT_BILL
    if re.search(r"(?<![A-Z0-9])(?:ALIPAY|TAOBAO)(?![A-Z0-9])|支付宝|淘宝",text,re.I):
        return SOURCE_ALIPAY_BILL
    return None

# A payment marker describes the rail, never the account that funded it.
HK_PAYMENT = re.compile(r"\bwechat\s*pay\s*(?:hong\s*kong|hk)\b|微信支付香港", re.I)

UNCATEGORIZED = ("Expenses:Uncategorized", "Income:Uncategorized")


def _month_of(d):
    return d.strftime("%Y-%m")


def wallet_target_month(evidence):
    """Resolve the wallet evidence month without guessing across a multi-month export."""
    from core.contracts.channel_schema import filename_month
    named_months = {m for item in evidence if (m := filename_month(item.source))}
    if len(named_months) == 1:
        return next(iter(named_months))
    months = {_month_of(item.date) for item in evidence}
    return next(iter(months)) if len(months) == 1 else None


def _norm_name(s):
    return re.sub(r"\s+", "", s or "")


# ── 候选行 ──────────────────────────────────────────────────────

class Row:
    """一条可贴的资金事实行（引用回 extracted 里的位置，贴的时候原位替换）。"""

    __slots__ = ("entries", "index", "entry", "channel")

    def __init__(self, entries, index, entry, channel=None):
        self.entries, self.index, self.entry = entries, index, entry
        self.channel = channel

    @property
    def key(self):
        u = self.entry.postings[0].units
        return (self.entry.date, u.number)


def _shot_funding(groups, root, month):
    from core import account_identity, wallet_funding
    if not root:
        return None, {}
    from core.adapters.account_declaration_file import list_accounts
    rows = account_identity.generate(root)
    declared = {r['account']: r for r in list_accounts(root)}
    targets = wallet_funding.shot_targets(root, rows, month, declared)
    return targets, wallet_funding.statement_index(root, groups, month, rows, declared) if targets else {}


def target_rows(groups, root=None, *, month=None, funding=None):
    """`[(渠道 id, 分录列表)]` → 可贴的 `Row`（港币、摘要命中该渠道特征）。"""
    from core.journal.core import data
    from core import wallet_funding
    from core.application.channel_catalogue import by_id
    allowed, statements = funding or _shot_funding(groups, root, month)
    targets = {(t['account_id'], t['account']) for t in allowed or ()}
    providers = by_id(shots_mod.CHANNEL)["enriches"]
    out = []
    for gi, (cid, entries) in enumerate(groups):
        if cid not in providers and cid != "demo_csv":
            continue
        for i, e in enumerate(entries):
            if not isinstance(e, data.Transaction) or not e.postings:
                continue
            u = e.postings[0].units
            if u is None or u.currency != "HKD":
                continue
            if allowed is not None and statements.get((gi, i)) not in targets:
                continue
            if wallet_funding.statement_provider(cid, e, month) not in providers:
                continue
            text = e.narration or ""
            if HK_PAYMENT.search(text) and not re.search(r"ADD\s+CARD|绑卡验证", text, re.I):
                out.append(Row(entries, i, e, cid))
    return out


# ── 配对（纯函数）──────────────────────────────────────────────

def _lag_days(it):
    """这条截图条目允许卡上日期滞后几天：退款条目（「退款-」前缀、`+HK$`）
    7 天，其余（支出、转账）0 天——严格同日。"""
    return REFUND_LAG_DAYS if (it.kind == "refund" and it.amount > 0) else 0


def _shot_candidate(it, row, history_start=None):
    if it.amount != row.key[1] or not 0 <= (row.key[0] - it.date).days <= _lag_days(it):
        return False

    if history_start is not None and it.date < history_start:
        return (it.kind == "refund" and it.amount > 0
                and _hk_bank_refund(row.entry))
    return True


def _hk_bank_refund(entry):
    return (entry.postings[0].units.number > 0
            and re.search(r"\bREFUND(?:ED)?\b|退款|退回|退货|退貨",
                          entry.narration or "", re.I) is not None)


GROUP_DETAIL = "同日同账户同币同额的完整来源组；逐笔商户仅作稳定展示分配，不构成一对一订单或退款原单证明。"


def _stable_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _member(fact, *, bank=False):
    fact = deepcopy(fact)
    entry_id = fact.pop("_entry_id", None)
    economic = deepcopy({k: v for k, v in fact.items() if k not in ("account_cn", "detail")})
    if bank:
        origin = economic.get("source") or {}
        if origin.get("serial") or origin.get("line"):
            origin.pop("row_context", None)
    identity = _stable_json(economic)
    return {**fact, "member_id": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24],
            **({"group_id": None} if bank else {})}, entry_id


def _group_context(root, month):
    """A request-local protection snapshot; no source or review writes."""
    if root is None or not month:
        return {}, []
    import yaml
    doc = review_queue_file.load_queue(root, month)
    protected = defaultdict(list)
    for item in doc.get("items") or []:
        if review_decisions.has_decision(item.get("decision")):
            protected[queue_identity.base_id(str(item.get("id") or ""))].append(item.get("description_group_basis"))
    for tid, d in review_decisions.overrides(doc).items():
        if review_decisions.has_decision(d):
            protected[queue_identity.base_id(tid)].append(d.get("description_group_basis"))
    path = Path(root) / "review" / f"{month}-enrich.yaml"
    if not path.is_file():
        return protected, []
    try:
        previous = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return protected, previous.get("groups") or []
    except (OSError, ValueError, yaml.YAMLError):
        return protected, None


def _equivalent_components(bank_facts, wallet_facts, edges, *, source, protection=({}, [])):
    """Shared set plan. Exact full components only; allocation is never proof."""
    reverse = defaultdict(set)
    for bi, indexes in enumerate(edges):
        for wi in indexes:
            reverse[wi].add(bi)
    seen = set()
    groups, assignments = [], []
    protected, previous = protection
    for start in range(len(bank_facts)):
        if start in seen or not edges[start]:
            continue
        bs, ws, todo = set(), set(), [("bank", start)]
        while todo:
            side, index = todo.pop()
            if side == "bank":
                if index in bs:
                    continue
                bs.add(index)
                todo.extend(("wallet", wi) for wi in edges[index])
            else:
                if index in ws:
                    continue
                ws.add(index)
                todo.extend(("bank", bi) for bi in reverse[index])
        seen.update(bs)
        if len(bs) < 2 or len(bs) != len(ws) or previous is None:
            continue
        if any(set(edges[bi]) != ws for bi in bs) or any(reverse[wi] != bs for wi in ws):
            continue
        banks = [bank_facts[i] for i in bs]
        wallets = [wallet_facts[i] for i in ws]
        try:
            keys = {(fact["date"], fact["currency"], Decimal(fact["amount"])) for fact in banks + wallets}
        except (KeyError, ValueError, TypeError):
            continue
        accounts = {fact.get("account") for fact in banks}
        if (len(keys) != 1 or len(accounts) != 1 or not next(iter(accounts))
                or next(iter(keys))[2] == 0
                or any(fact.get("account") not in (None, next(iter(accounts))) for fact in wallets)):
            continue
        members_b = [(bi, *_member(bank_facts[bi], bank=True)) for bi in bs]
        members_w = [(wi, *_member(wallet_facts[wi])) for wi in ws]
        members_b.sort(key=lambda row: row[1]["member_id"])
        members_w.sort(key=lambda row: row[1]["member_id"])
        if (len({m[1]["member_id"] for m in members_b}) != len(bs)
                or len({m[1]["member_id"] for m in members_w}) != len(ws)):
            continue
        signature = {"source": source, "bank": [m[1]["member_id"] for m in members_b],
                     "wallet": [m[1]["member_id"] for m in members_w]}
        group_id = "set-" + hashlib.sha256(_stable_json(signature).encode("utf-8")).hexdigest()[:24]
        bank_ids = set(signature["bank"])
        if any(bank_ids.intersection(m.get("member_id") for m in old.get("bank_members") or [])
               and old.get("id") != group_id for old in previous):
            continue
        bases = [{"id": group_id, "bank_member_id": b[1]["member_id"],
                  "selected_wallet_member_id": w[1]["member_id"]} for b, w in zip(members_b, members_w)]
        if any(basis not in bases for _, _, entry_id in members_b + members_w if entry_id
               for basis in protected.get(queue_identity.base_id(entry_id), [])):
            continue
        group = {"id": group_id, "level": "set", "assignment": "stable_display", "unique": False,
                 "source": source, "match": "group_equivalent", "detail": GROUP_DETAIL,
                 "bank_members": [m[1] for m in members_b], "wallet_members": [m[1] for m in members_w]}
        groups.append(group)
        assignments.extend((b[0], w[0], group) for b, w in zip(members_b, members_w))
    groups.sort(key=lambda group: group["id"])
    return groups, assignments


def _group_entry(entry, group, bank_member_id, wallet_member_id):
    meta = {key: value for key, value in (entry.meta or {}).items()
            if key not in (*REFUND_PROOF_FIELDS, "wallet_serial", "wallet_order_state")}
    meta.update(wallet_match="group_equivalent", enrich_group_id=group["id"],
                enrich_group_bank_member_id=bank_member_id,
                enrich_group=_stable_json({**group, "selected_wallet_member_id": wallet_member_id}))
    return entry._replace(meta=meta, tags=frozenset(set(entry.tags or ()) | {"confirmation-needed"}))


def match(items, rows, history_start=None, *, root=None, month=None, allow_groups=True):
    ""










    by_amount = defaultdict(list)
    for r in rows:
        by_amount[r.key[1]].append(r)
    cand, rev = {}, defaultdict(list)          # id(条目) → [Row]；id(行) → [条目]
    for it in items:
        rs = [r for r in by_amount.get(it.amount, ())
              if _shot_candidate(it, r, history_start)]
        cand[id(it)] = rs
        for r in rs:
            rev[id(r)].append(it)
    pos_i = {id(i): n for n, i in enumerate(items)}
    pos_r = {id(r): n for n, r in enumerate(rows)}
    from core.adapters.account_declaration_file import account_names
    names = account_names(Path(root)) if root is not None else {}
    bank_facts = [{**_shot_bank_fact(row), "account_cn": names.get(row.entry.postings[0].account),
                   "_entry_id": queue_identity.txn_id(row.entry)} for row in rows]
    wallet_facts = [{**_shot_group_fact(item),"account_cn":None} for item in items]
    from core.wallet_funding import evidence_key, resolve_edges
    selected, tokens = resolve_edges(root, month, shots_mod.CHANNEL, wallet_facts,
        [evidence_key(_shot_bank_fact(row, diagnostic=True), row.entry, row.channel) for row in rows],
        [(pos_i[id(it)], pos_r[id(row)]) for it in items for row in cand[id(it)]])
    if selected:
        reserved = set(selected.values())
        rev.clear()
        for wi, it in enumerate(items):
            cand[id(it)] = ([rows[selected[wi]]] if wi in selected else
                            [row for row in cand[id(it)] if pos_r[id(row)] not in reserved])
            for row in cand[id(it)]:
                rev[id(row)].append(it)
    group_edges = [[pos_i[id(it)] for it in rev[id(row)]] for row in rows]
    groups, allocations = (_equivalent_components(bank_facts, wallet_facts, group_edges,
        source=shots_mod.CHANNEL, protection=_group_context(root, month)) if allow_groups else ([], []))
    grouped = {id(rows[bi]): (items[wi], rows[bi], group) for bi, wi, group in allocations}
    matched, unmatched, used, seen = [], [], set(), set()
    for it in items:
        if id(it) in seen:
            continue
        seen.add(id(it))
        if not cand[id(it)]:
            unmatched.append((it, "no_candidate"))
            continue
        its, rs, seen_r, todo = [], [], set(), [("i", it)]   # 连通块
        while todo:
            kind, x = todo.pop()
            if kind == "i":
                its.append(x)
                for r in cand[id(x)]:
                    if id(r) not in seen_r:
                        seen_r.add(id(r))
                        rs.append(r)
                        todo.append(("r", r))
            else:
                for i in rev[id(x)]:
                    if id(i) not in seen:
                        seen.add(id(i))
                        todo.append(("i", i))
        its.sort(key=lambda i: pos_i[id(i)])
        rs.sort(key=lambda r: pos_r[id(r)])
        if len(its) == 1 and len(rs) == 1:
            pairs = [(its[0], rs[0])]
        elif all(id(row) in grouped for row in rs):
            pairs = [(grouped[id(row)][0], row) for row in rs]
        else:
            unmatched += [(i, "ambiguous") for i in its]
            continue
        matched += pairs
        used.update(id(r) for _i, r in pairs)
    return {"matched": matched, "unmatched": unmatched, "groups": groups,
            "candidates": cand,
            "tokens": {(id(items[w]), id(rows[b])): token for (w, b), token in tokens.items()},
            "group_assignments": [(item, row, group) for item, row, group in grouped.values()],
            "rows_unmatched": [r for r in rows if id(r) not in used]}


def enriched_entry(e, item, ref, config=None):
    """贴上：新 payee + 留痕 meta + （待分类时）重跑分类。身份（txn_id）不变。"""
    meta = dict(e.meta or {})
    meta.setdefault(PAYEE_RAW_META, e.payee or "")
    meta[ENRICHED_FROM_META] = SOURCE_WECHATHK_SHOT
    meta[ENRICH_REF_META] = ref
    payee = item.merchant
    postings = list(e.postings)
    if config is not None:
        from importers.rules import classify
        for k, p in enumerate(postings):
            if p.account in UNCATEGORIZED:
                new = classify(config, e.narration or "", payee, p.account,
                               month=_month_of(e.date), txn=e)
                if new and new != p.account:
                    postings[k] = p._replace(account=new)
    return e._replace(payee=payee, meta=meta, postings=postings)


def _wallet_window(month):
    from datetime import timedelta
    from importers.month_window import window
    from importers.wallet_evidence import REFUND_WINDOW_DAYS
    start,end=window(month)
    return start-timedelta(days=REFUND_WINDOW_DAYS),start,end


def run_wallet(groups, evidence, month, config=None, apply=True, history_errors=(), evidence_conflicts=0, selection=None, root=None):
    """Match distinct wallet identities to explicitly marked bank payment rows.

    This is auxiliary enrichment only: candidate transactions are replaced in
    their existing source list, preserving the bank's cash postings.
    """
    from core.journal.core import data
    from core.application.channel_catalogue import by_id
    from importers.wallet_evidence import (bank_history_window_days,
        enrich as enrich_wallet, evidence_in_window, is_candidate, match)

    evidence = list(evidence)
    target_month = month or wallet_target_month(evidence)
    if target_month:
        from datetime import timedelta
        _lower,start,end = _wallet_window(target_month)
        in_month_evidence = [item for item in evidence
                             if evidence_in_window(item, start, end)]
    else:
        # Without a target, a multi-month wallet export has no safe period to
        # reconcile. Keep its count visible, but do not let it match a bank row.
        in_month_evidence = []
    other_month_wallet = (len(evidence) - len(in_month_evidence)
                          if target_month else 0)
    unscoped_wallet = len(evidence) if target_month is None else 0



    statement_rows, known, bound, owners = {}, set(), {}, {}
    if root and target_month:
        from core import account_identity, wallet_funding
        registry = account_identity.generate(root)
        bound = wallet_funding.links(root)
        owners = {a: r['id'] for r in registry for a in r['beancount_accounts']}
        known = {a for r in registry if r['source'].get('kind') == 'channel' for a in r['beancount_accounts']}
        statement_rows = wallet_funding.statement_index(root, groups, target_month, registry)
        def linked(item):
            owner = owners.get(item.wallet_account)
            if owner not in bound:
                return True
            return any(t['account'] == item.account and t['account_id'] == owners.get(item.account)
                       for t in bound[owner])
        in_month_evidence = [w for w in in_month_evidence if linked(w)]

    locations, banks, history_blocked, bank_kinds, bank_channels = [], [], [], [], []
    for gi, (cid, entries) in enumerate(groups):
        if cid in ("wechat","alipay_cn","wechathk_shots"):
            continue
        if (by_id(cid) or {}).get("community_csv"):
            # These manual accounts carry no evidence of a domestic card link.
            continue
        for index, entry in enumerate(entries):
            if (isinstance(entry, data.Transaction)
                    and _wallet_kind(entry)):
                if entry.postings and entry.postings[0].account in known and (gi, index) not in statement_rows:
                    continue
                if target_month and not start <= entry.date < end:
                    continue
                if (history_errors and target_month
                        and entry.date < start + timedelta(days=bank_history_window_days(entry))):
                    history_blocked.append((entries,index))
                    continue
                locations.append((entries, index))
                banks.append(entry)
                bank_kinds.append(_wallet_kind(entry))
                bank_channels.append(cid)
    tokens = {}
    def resolve(edges):
        if not root or history_errors or evidence_conflicts or not edges:
            return {}
        from core.wallet_funding import evidence_key, resolve_edges
        facts = [evidence_key(_shot_bank_fact(Row(entries, index, bank, cid), diagnostic=True), bank, cid)
                 for (entries, index), bank, cid in zip(locations, banks, bank_channels)]
        wallets = [{**_wallet_report_fact(w), "wallet_account": w.wallet_account, "kind": w.kind}
                   for w in in_month_evidence]
        selected, offered = resolve_edges(root, target_month, "card", wallets, facts, edges)
        tokens.update(offered)
        return selected
    plan = match(banks, in_month_evidence, resolve=resolve)
    if evidence_conflicts:
        # A contradictory stable transaction ID is not an extra independent
        # row to discard in order to manufacture a unique match.
        plan.update(matches=[],bank_states=["ambiguous"]*len(banks))
        plan["counts"].update(matched=0,unmatched=0,ambiguous=len(banks),
                              unmatched_wallet=len(in_month_evidence),ambiguous_wallet=0)
    equivalent_groups, group_pairs = [], {}
    if not history_errors and not evidence_conflicts and target_month:
        from core.adapters.account_declaration_file import account_names
        names = account_names(Path(root)) if root is not None else {}
        protection = _group_context(root, target_month)
        for kind in sorted(set(bank_kinds)):
            bis = [i for i, value in enumerate(bank_kinds) if value == kind]
            wis = [i for i, wallet in enumerate(in_month_evidence) if wallet.kind == kind]
            bank_facts = [{**_shot_bank_fact(Row(locations[i][0], locations[i][1], banks[i], bank_channels[i])),
                           "account_cn": names.get(banks[i].postings[0].account),
                           "_entry_id": queue_identity.txn_id(banks[i])} for i in bis]
            wallet_facts = []
            for wi in wis:
                wallet = in_month_evidence[wi]
                aliases = _wallet_aliases(groups, wallet)
                wallet_facts.append({"date":wallet.date.isoformat(),"time":wallet.time,
                    "amount":str(wallet.amount),"currency":wallet.currency,"merchant":wallet.payee,
                    "narration":wallet.narration,"account":wallet.account,"type":wallet.settlement_state,
                    "account_cn":names.get(wallet.account),
                    "refs":[wallet.source],"source":{"file":wallet.source,"line":None,
                       "serial":wallet.serial,"wallet_account":wallet.wallet_account},
                    "_entry_id":queue_identity.txn_id(aliases[0][2]) if len(aliases)==1 else None})
            edges = [[j for j, wi in enumerate(wis) if is_candidate(banks[bi], in_month_evidence[wi])]
                     for bi in bis]
            proposed, assigned = _equivalent_components(bank_facts,wallet_facts,edges,
                                                        source=kind,protection=protection)
            for group in proposed:
                allocations = [(bis[bi],wis[wi],bi,wi) for bi,wi,g in assigned if g["id"]==group["id"]]
                if any(plan["bank_states"][bi]!="ambiguous" for bi,_wi,_b,_w in allocations):
                    continue
                if any(len(_wallet_aliases(groups,in_month_evidence[wi]))>1 for _bi,wi,_b,_w in allocations):
                    continue
                equivalent_groups.append(group)
                for bi,wi,b,w in allocations:
                    plan["matches"].append({"bank_index":bi,"wallet_index":wi})
                    plan["bank_states"][bi]="group_equivalent"
                    group_pairs[bi]=(group,_member(bank_facts[b],bank=True)[0]["member_id"],
                                     _member(wallet_facts[w])[0]["member_id"])
        plan["counts"].update(matched=len(plan["matches"]),ambiguous=plan["bank_states"].count("ambiguous"),
                              ambiguous_wallet=len(in_month_evidence)-len(plan["matches"])-len(plan["unmatched_wallet"]))
    if selection is not None:
        selected={p["bank_index"]:p["wallet_index"] for p in plan["matches"]}
        for index,state in enumerate(plan["bank_states"]):
            selection.append({"location":locations[index],"state":state,
                "wallet":in_month_evidence[selected[index]] if index in selected else None})
        # Missing history cannot certify a CNY mirror either. Keep these
        # locations visible to the raw-cash guard even though matching skipped
        # them; the report still counts them as unmatched/history-blocked.
        selection.extend({"location":location,"state":"ambiguous","wallet":None}
                         for location in history_blocked)
    if apply:
        from importers.rules import classify
        for entries,index in history_blocked:
            entries[index] = entries[index]._replace(meta={**(entries[index].meta or {}),"wallet_match":"unmatched"})
        for bank_index, state in enumerate(plan["bank_states"]):
            entries, index = locations[bank_index]
            bank = entries[index]
            meta = dict(bank.meta or {})
            meta["wallet_match"] = "unique" if state == "matched" else state
            entries[index] = bank._replace(meta=meta)
        for pair in plan["matches"]:
            bank_index, wallet_index = pair["bank_index"], pair["wallet_index"]
            entries, index = locations[bank_index]
            bank = entries[index]
            wallet = in_month_evidence[wallet_index]
            enriched = enrich_wallet(bank, wallet)
            if bank_index in group_pairs:
                enriched = _group_entry(enriched, *group_pairs[bank_index])
            postings = list(enriched.postings)
            for p_index, posting in enumerate(postings):
                if posting.account not in UNCATEGORIZED:
                    continue
                classified = classify(config or {},
                                      wallet.narration or "", wallet.payee,
                                      posting.account,
                                      month=_month_of(bank.date), txn=bank)
                if classified and classified != posting.account:
                    postings[p_index] = posting._replace(account=classified)
            entries[index] = enriched._replace(postings=postings)

    report = {
        "version": VERSION,
        "month": target_month,
        "groups": equivalent_groups,
        "sources": {SOURCE_WECHAT_BILL: {
            "matched": plan["counts"]["matched"],
            "unmatched": plan["counts"]["unmatched"]+len(history_blocked),
            "ambiguous": plan["counts"]["ambiguous"],
            "unmatched_wallet": plan["counts"]["unmatched_wallet"],
            "ambiguous_wallet": plan["counts"]["ambiguous_wallet"],
            "bank_rows": len(banks)+len(history_blocked),
            "wallet_rows": len(in_month_evidence),
            "wallet_rows_received": len(evidence),
            "other_month_wallet": other_month_wallet,
            "unscoped_wallet": unscoped_wallet,
            "target_month_unresolved": bool(evidence and target_month is None),
            "prior_month_wallet": sum(item.date < start for item in in_month_evidence) if target_month else 0,
            "history_blocked_banks": len(history_blocked),
            "evidence_conflicts": evidence_conflicts,
            "history_errors": list(history_errors),
        }},
    }
    kinds={e.kind for e in evidence}|set(bank_kinds)
    matched_wallets={p["wallet_index"] for p in plan["matches"]}
    no_candidate_wallets=set(plan["unmatched_wallet"])
    # Prior-period candidates only assist matching. Unused ones are not this
    # month's missing evidence; keep the full set for ambiguity classification.
    current_unmatched = {i for i in no_candidate_wallets
                         if target_month and start <= in_month_evidence[i].date < end}
    # A domestic card row already retained from the same wallet source is an
    # independent cash fact. No bank statement is needed to recognize it.
    from importers.mirror import statement_cash
    independent = {i for i in current_unmatched if in_month_evidence[i].currency == "CNY"
                   and not statement_cash(config, in_month_evidence[i].account)
                   and len(_wallet_aliases(groups, in_month_evidence[i])) == 1}
    report_unmatched_wallets = current_unmatched - independent
    sources={}
    for kind in sorted(kinds or {SOURCE_WECHAT_BILL}):
        bank_ids=[i for i,k in enumerate(bank_kinds) if k==kind]
        wallet_ids=[i for i,e in enumerate(in_month_evidence) if e.kind==kind]
        received_count=sum(e.kind==kind for e in evidence)
        blocked_count=sum(_wallet_kind(entries[index])==kind for entries,index in history_blocked)
        src=dict(report["sources"][SOURCE_WECHAT_BILL])
        src.update(matched=sum(plan["bank_states"][i]=="matched" for i in bank_ids),
                   group_equivalent=sum(plan["bank_states"][i]=="group_equivalent" for i in bank_ids),
                   unmatched=sum(plan["bank_states"][i]=="unmatched" for i in bank_ids)+blocked_count,
                   ambiguous=sum(plan["bank_states"][i]=="ambiguous" for i in bank_ids),
                   bank_rows=len(bank_ids)+blocked_count,wallet_rows=len(wallet_ids),
                   wallet_rows_received=received_count,
                   other_month_wallet=received_count-len(wallet_ids) if target_month else 0,
                   unscoped_wallet=received_count if target_month is None else 0,
                   independent_wallet=sum(i in independent for i in wallet_ids),
                   unmatched_wallet=sum(i in report_unmatched_wallets for i in wallet_ids),
                   ambiguous_wallet=sum(i not in no_candidate_wallets and i not in matched_wallets for i in wallet_ids),
                   prior_month_wallet=sum(in_month_evidence[i].date < start for i in wallet_ids) if target_month else 0)
        sources[kind]=src
    report["sources"]=sources
    def bank_fact(bank, index):
        entries, row_index = locations[index]
        return _shot_bank_fact(Row(entries, row_index, bank, bank_channels[index]), diagnostic=True)
    report["issues"] = []
    for i, (bank, state) in enumerate(zip(banks, plan["bank_states"])):
        if state in ("matched", "group_equivalent"):
            continue
        bank_evidence = bank_fact(bank, i)
        candidates = [{"side": "wallet", "fact": _wallet_report_fact(wallet), "differences": [],
                       **({"choice": tokens[wi, i]} if (wi, i) in tokens else {})}
                      for wi, wallet in enumerate(in_month_evidence)
                      if wi not in matched_wallets and wallet.kind == bank_kinds[i] and is_candidate(bank, wallet)]
        ambiguous = state == "ambiguous"
        report["issues"].append({
            "source": bank_kinds[i], "group_id": None, "status": state,
            "code": "wallet_evidence_conflict" if evidence_conflicts else
                    "ambiguous" if ambiguous else "wallet_missing_evidence",
            **{key: bank_evidence[key] for key in ("date", "account", "amount", "currency")},
            "detail": "钱包与银行有多个候选，不能自动关联" if ambiguous else
                      "银行流水没有对应的钱包交易凭据",
            "evidence": {"bank": bank_evidence, "candidates": candidates},
            "required_evidence": ["能区分候选的订单号或银行交易参考号"] if candidates else
                                 ["对应交易的原始钱包记录，含日期、支付方式及原币金额"],
        })
    for wi in sorted(report_unmatched_wallets):
        wallet = in_month_evidence[wi]
        wallet_evidence = _wallet_report_fact(wallet)
        refund = wallet.settlement_state == "refund"
        report["issues"].append({
            "source": wallet.kind, "status": "missing_evidence", "group_id": None,
            "code": "bank_refund_missing" if refund else "funding_evidence_missing",
            "requires_statement": statement_cash(config, wallet.account),
            **{key: wallet_evidence[key] for key in ("date", "account", "amount", "currency")},
            "detail": "钱包显示退款，出资银行流水中没有对应到账凭据" if refund else
                      "钱包记录未找到原币原额及方向一致的出资银行流水",
            "evidence": {"wallet": wallet_evidence, "candidates": []},
            "required_evidence": ["出资银行的实际到账退款流水"] if refund else
                                 ["出资账户账单，需有同币同额或明确披露的原币金额"],
        })
    return report


def _wallet_report_fact(wallet):
    return {"date": wallet.date.isoformat(), "amount": str(wallet.amount),
            "currency": wallet.currency, "merchant": wallet.payee,
            "narration": wallet.narration, "account": wallet.account,
            "time": wallet.time, "type": wallet.settlement_state,
            "source": {"file": wallet.source, "line": wallet.source_line,
                       "serial": wallet.serial}}


def _wallet_aliases(groups, wallet):
    from core.journal.core import data
    cid = {"wechat_bill":"wechat", "alipay_bill":"alipay_cn"}.get(wallet.kind)
    return [(items,j,e) for channel,items in groups if channel==cid for j,e in enumerate(items)
            if isinstance(e,data.Transaction) and wallet.serial
            and str((e.meta or {}).get("serial") or "")==wallet.serial and e.date==wallet.date
            and Path(str((e.meta or {}).get("filename") or "")).name==Path(wallet.source).name
            and e.postings and e.postings[0].account==wallet.account
            and getattr(e.postings[0].units,"currency",None)==wallet.currency
            and getattr(e.postings[0].units,"number",None)==wallet.amount]


def _choose_cash_mirrors(groups, selection, evidence, root, apply=True):
    """Unique same-CNY evidence preserves the established wallet-primary identity.

    Cross-currency cash remains bank-primary. Ambiguous CNY wallet cash cannot
    double the bank; already judged ambiguous rows stop before output is written.
    """
    from core.journal.core import data
    from dataclasses import replace
    from importers.wallet_evidence import from_transaction, is_candidate
    wallet_kinds={"wechat":SOURCE_WECHAT_BILL,"alipay_cn":SOURCE_ALIPAY_BILL}
    remove={};wallet_groups=[(cid,entries) for cid,entries in groups if cid in wallet_kinds]
    for chosen in selection:
        entries,index=chosen["location"];bank=entries[index];wallet=chosen["wallet"]
        if chosen["state"]=="group_equivalent" and wallet is not None:
            # The complete equal set keeps bank cash/IDs; never select wallet
            # cash or transfer an order ID to a particular bank member.
            if apply:
                for items,j,_entry in _wallet_aliases(groups,wallet):
                    remove.setdefault(id(items),set()).add(j)
        elif chosen["state"]=="matched" and wallet is not None:
            wallet_cid={"wechat_bill":"wechat","alipay_bill":"alipay_cn"}.get(wallet.kind)
            aliases=[(items,j,e) for cid,items in groups if cid==wallet_cid for j,e in enumerate(items)
                     if isinstance(e,data.Transaction) and wallet.serial
                     and str((e.meta or {}).get("serial") or "")==wallet.serial and e.date==wallet.date
                     and (str((e.meta or {}).get("filename") or "").startswith("<")
                          or Path(str((e.meta or {}).get("filename") or "")).name==Path(wallet.source).name)
                     and e.postings and e.postings[0].account==wallet.account
                     and getattr(e.postings[0].units,"currency",None)==wallet.currency
                     and getattr(e.postings[0].units,"number",None)==wallet.amount]
            if (aliases and bank.postings[0].units.currency==wallet.currency=="CNY"
                    and bank.postings[0].units.number==wallet.amount):
                if not apply:
                    continue
                remove.setdefault(id(entries),set()).add(index)
                for items,j,e in aliases:
                    items[j]=e._replace(meta={**(e.meta or {}),"wallet_match":"unique","cash_primary":"wallet",
                        "enriched_from":wallet.kind,"display_narration":wallet.narration,
                        "description_source_wallet":wallet.source,
                        "description_source_bank":str((bank.meta or {}).get("filename") or "").replace("\\","/").split("/")[-1],
                        "bank_narration":bank.narration,"bank_settlement_date":bank.date.isoformat()})
        elif chosen["state"]=="ambiguous":
            if getattr(bank.postings[0].units,"currency",None)!="CNY":
                continue
            for cid,items in wallet_groups:
                for j,e in enumerate(items):
                    if not isinstance(e,data.Transaction) or not e.postings:
                        continue
                    leg=e.postings[0]
                    if getattr(leg.units,"currency",None)!="CNY":
                        continue
                    # Rebuild from original cash groups even if conflicting
                    # evidence was entirely removed by deduplication.
                    try:
                        raw=from_transaction(e,str((e.meta or {}).get("filename") or ""),cid)
                    except ValueError:
                        continue
                    raw=replace(raw,kind=wallet_kinds[cid])
                    if (bank.postings[0].units.number!=raw.amount or not is_candidate(bank,raw)):
                        continue
                    raise ValueError("钱包与银行存在多个同额候选，不能确定镜像；请核对原件，原事实及已确认决定不会被覆盖")
    for _cid,entries in groups:
        indexes=remove.get(id(entries),set())
        if indexes:
            entries[:]=[e for j,e in enumerate(entries) if j not in indexes]


def run_all(shot_paths, groups, evidence, month, config=None, apply=True, root=None, shot_parser=None):
    """Run one in-memory shots → wallet → mirror plan.

    The plan owns deep copies of groups, evidence and config, preserving the
    identity-based classification sentinel. Every stage sees the previous
    stage's changes, as in extraction. Parser/rule caches fill normally;
    planning never replaces or rolls back module caches. Apply publishes the
    planned lists only after every cash guard succeeds; failures leave the
    caller's original transactions untouched.
    Only the extraction hook and report writer persist results; this function
    never writes a report, even when REPORT_ENV is set. Preview keeps the old
    omission of the screenshot-only ``reclassified`` output key.
    """
    original_groups=groups
    from china_bean_importers.common import SAME_AS_NARRATION
    groups, evidence, config = deepcopy(
        (groups, evidence, config), {id(SAME_AS_NARRATION): SAME_AS_NARRATION})
    report = _run_all(shot_paths, groups, evidence, month, config, root, shot_parser)
    if report is not None:
        if apply:
            for (_cid,original),(_planned_cid,planned) in zip(original_groups,groups):
                if original!=planned:
                    original[:]=planned
        else:
            report["sources"].get(shots_mod.CHANNEL, {}).pop("reclassified", None)
    return report


def _run_all(shot_paths, groups, evidence, month, config, root, shot_parser=None):
    """Apply the complete plan to owned memory; no persistence belongs here."""
    if not month and evidence:
        month = wallet_target_month(evidence)
    from importers import wallet_evidence_history as history
    from importers.wallet_evidence import evidence_in_window
    prior = {"evidence":(),"files":[],"errors":[],"dependencies":{}}
    if root is not None and month and any(cid not in ("wechat","alipay_cn","wechathk_shots") for cid,_ in groups):
        prior = history.load(root,month,config or {})
    all_evidence=[*evidence,*prior["evidence"]]
    candidates=all_evidence
    if month:
        lower,start,end=_wallet_window(month)
        candidates=[e for e in all_evidence if lower <= e.date < end]
    # Detect contradictory states before the narrower payment/refund window
    # can hide one side of the same original wallet identity.
    dedup = history.deduplicate(candidates)
    eligible=[e for e in dedup["evidence"] if evidence_in_window(e,start,end)] if month else dedup["evidence"]
    reports = []
    if shot_paths or month and target_rows(groups, root, month=month):
        reports.append(run(shot_paths, groups, month, config=config, apply=True, root=root, parse=shot_parser))
    if (eligible or prior["errors"] or dedup["conflicts"]
            or any(_wallet_kind(e) for cid,entries in groups if cid not in ("wechat","alipay_cn","wechathk_shots")
                   for e in entries if hasattr(e,"postings"))):
        selection=[]
        report = run_wallet(groups,eligible,month,config=config,apply=True,
                            history_errors=prior["errors"],evidence_conflicts=dedup["conflicts"],selection=selection,root=root)
        try:
            _choose_cash_mirrors(groups,selection,eligible,root,apply=True)
        except ValueError as exc:
            # Never publish ambiguous cash. Preserve the actionable preview.
            if any(c.get("choice") for issue in report["issues"]
                   for c in issue.get("evidence", {}).get("candidates", [])):
                exc.payment_report = {**report, "blocking": True}
            raise
        for kind,source in report["sources"].items():
            received=[e for e in all_evidence if e.kind==kind]
            selected=[e for e in all_evidence if e.kind==kind
                      and (not month or evidence_in_window(e,start,end))]
            source.update(history_files=prior["files"],duplicate_wallet_records=dedup["duplicates"],
                    wallet_rows_received=len(received),
                    other_month_wallet=len(received)-len(selected) if month else 0,
                    unscoped_wallet=len(received) if not month else 0)
        reports.append(report)
    if not reports:
        return None
    sources = {}
    files = {}
    issues = []
    equivalent_groups = []
    for report in reports:
        sources.update(report["sources"])
        files.update(report.get("files", {}))
        issues.extend(report.get("issues",[]))
        equivalent_groups.extend(report.get("groups", []))
    return {"version": VERSION, "month": month, "sources": sources,
            "files": files,"issues":issues,"groups":equivalent_groups}


def _input_root(paths):
    explicit=os.environ.get("LEDGER_ROOT")
    if explicit:
        return Path(explicit)
    roots={Path(p).resolve().parents[2] for p in paths if Path(p).resolve().parent.parent.name == "imports"}
    return next(iter(roots)) if len(roots)==1 else None


# ── 截图读取（含 OCR 不可用）────────────────────────────────────


def target_month(paths, *, month=...):
    env = os.environ.get("LEDGER_MONTH") if month is ... else month
    if env:
        return env
    months = Counter(shots_mod.shot_month(p) for p in paths)
    months.pop(None, None)
    return months.most_common(1)[0][0] if months else None


# ── 一次贴合（钩子与识别复核共用）───────────────────────────────

def _shot_fact(item):
    return {"date": item.date.isoformat(), "amount": str(item.amount),
            "currency": "HKD", "merchant": item.merchant,
            "narration": item.note, "account": None,
            "source": {"file": item.refs[0] if item.refs else "", "line": None,
                       "row_context": {"time": item.time, "kind": item.kind,
                                       "refs": sorted(item.refs), "y": item.y}}}


def _shot_group_fact(item):
    fact = _shot_fact(item)
    refs = sorted(item.refs)
    fact["source"]["file"] = refs[0] if refs else ""
    return {**fact, "time": item.time, "type": item.kind, "refs": refs}


def _shot_bank_fact(row, *, diagnostic=False):
    bank = row.entry
    meta = bank.meta or {}
    line = meta.get("lineno") or 0
    if row.channel == "za" and not diagnostic:
        # The original ZA parser reported zero. The real PDF locator is for
        # diagnostics and cannot replace an established equivalent-group key.
        line = 0
    source = {"file": Path(str(meta.get("filename") or "")).name, "line": line}


    source["row_context"] = {"channel": row.channel, "index": row.index,
                             "basis": "enrich_input_entries"}
    if meta.get("serial"):
        source["serial"] = str(meta["serial"])
    return {"date": bank.date.isoformat(), "amount": str(row.key[1]),
            "currency": bank.postings[0].units.currency,
            "account": bank.postings[0].account, "merchant": bank.payee or "",
            "narration": bank.narration or "", "source": source}


def _shot_issue(fact, side, reason, candidates=(), *, refund=False):
    if reason == "ambiguous":
        detail = "同日同额或结算窗口内有多个候选，仍需独立证据分辨"
        required = ["可区分每笔交易的交易时间、商户或订单参考号"]
    elif reason == "history_error":
        detail = "历史微信香港截图不完整，无法证明唯一退款候选"
        required = ["前月完整的微信香港退款截图或该笔原始退款详情"]
    elif refund:
        detail = ("银行已收到退款，未找到相同金额的微信香港退款记录" if side == "bank"
                  else "微信香港截图有退款记录，尚无对应的银行到账凭据")
        required = (["覆盖银行到账日及前 7 天的微信香港退款记录，含金额和时间"]
                    if side == "bank" else ["出资银行的实际到账退款流水"])
    else:
        detail = ("银行扣款未找到同日同额的微信香港截图记录" if side == "bank"
                  else "微信香港截图记录未找到同日同额的银行扣款")
        required = (["相同交易日的完整微信香港交易截图，含金额和时间"]
                    if side == "bank" else ["该交易日的实际扣款流水"])
    candidate_side = "bank" if side == "wallet" else "wallet"
    return {"source": shots_mod.CHANNEL,
            "status": "ambiguous" if reason == "ambiguous" else
                      "missing_evidence" if reason == "history_error" else "unmatched",
            "code": "wallet_refund_missing" if reason == "no_candidate" and refund and side == "bank"
                    else "bank_refund_missing" if reason == "no_candidate" and refund else reason,
            "group_id": None,
            **{key: fact.get(key) for key in ("date", "amount", "currency", "account")},
            "detail": detail, "required_evidence": required,
            "evidence": {side: fact, "candidates": [
                {"side": candidate_side, "fact": candidate, "differences": [
                    "同日期、币种和带方向金额" if candidate.get("date") == fact.get("date")
                    else "同币种金额；银行日期在退款结算窗口内"
                ]} for candidate in candidates
            ]},
            "counts": {f"{candidate_side}_candidates": len(candidates)}}


REFUND_PROOF_FIELDS = (
    "refund_original_date", "refund_original_time", "refund_original_amount",
    "refund_original_merchant", "refund_original_source", "refund_original_source_sha256",
    "refund_requested_amount",
)


def _refund_original_proofs(items, docs, files, month):
    """Parser-only, bidirectionally unique annotation proof; no original link.

    The refund amount is compared to a separately parsed red annotation, never
    used to supply one. Merged overlaps must agree; a source reference must
    point to an original document that actually carries this annotation.
    """
    if any(state.get("code") != "ok" or state.get("unreadable") for state in files.values()):
        return {}
    def candidate(original, refund):
        requested = getattr(original, "refund_requested_amount", None)
        if (original.kind != "payment" or original.amount >= 0
                or not isinstance(requested, Decimal) or not requested.is_finite()
                or requested <= 0 or requested > abs(original.amount)
                or getattr(original, "refund_requested_currency", None) != "HKD"
                or requested != refund.amount
                or not _norm_name(original.merchant)
                or _norm_name(original.merchant) != _norm_name(refund.merchant)
                or original.date > refund.date):
            return False
        if original.date == refund.date:
            valid = r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?"
            if (not re.fullmatch(valid, original.time) or not re.fullmatch(valid, refund.time)
                    or original.time >= refund.time):
                return False
        return True
    refunds = [it for it in items if it.kind == "refund" and it.amount > 0]
    graph = {id(refund): [original for original in items if candidate(original, refund)]
             for refund in refunds}
    result = {}
    for refund in refunds:
        originals = graph[id(refund)]
        if len(originals) != 1:
            continue
        original = originals[0]
        if sum(any(it is original for it in graph[id(other)]) for other in refunds) != 1:
            continue
        # A merged item's first ref may be an overlapping image without the
        # red annotation. Bind the proof hash to an image that contains it.
        source = next((name for name, doc in docs if name in original.refs
                       and files.get(name, {}).get("sha256")
                       and any(raw.key == original.key
                               and _norm_name(raw.merchant) == _norm_name(original.merchant)
                               and getattr(raw, "refund_requested_amount", None) == refund.amount
                               and getattr(raw, "refund_requested_currency", None) == "HKD"
                               for raw in doc.get("items", ()))), None)
        if source is None:
            continue
        source_ref = source if "/" in source else f"imports/{month}/{source}"
        result[id(refund)] = {
            "refund_original_date": original.date.isoformat(),
            "refund_original_time": original.time,
            "refund_original_amount": f"{abs(original.amount):.2f} HKD",
            "refund_original_merchant": original.merchant,
            "refund_original_source": source_ref,
            "refund_original_source_sha256": files[source]["sha256"],
            "refund_requested_amount": f"{refund.amount:.2f} HKD",
        }
    return result


def run(shot_paths, groups, month, config=None, apply=True, parse=None, root=None):
    ""






    if month:
        shot_paths = [p for p in shot_paths
                      if shots_mod.shot_month(p) in (None, month)]
    shot = read_shots(shot_paths, parse=parse)
    from importers import wallet_evidence_history as history
    prior = history.load_shots(root, month, parse=parse) if root is not None and month else {
        "docs": [], "files": {}, "errors": []}
    items = shots_mod.merge_shots([*shot["docs"], *prior["docs"]], month) if month else []
    current_refs = {name for name, _doc in shot["docs"]}
    in_month = [it for it in items if _month_of(it.date) == month
                and any(ref in current_refs for ref in it.refs)]
    funding = _shot_funding(groups, root, month)
    rows = [r for r in target_rows(groups, root, month=month, funding=funding)
            if not month or _month_of(r.entry.date) == month]
    from core.wallet_funding import missing_statements
    incomplete = bool((shot_paths or prior['docs']) and funding[0] and missing_statements(
        root, shots_mod.CHANNEL, groups, funding[0], month=month, statements=funding[1]))
    if incomplete:
        rows = []
    start = _wallet_window(month)[1] if month else None
    lower = _wallet_window(month)[0] if month else None
    historical = [it for it in items if lower <= it.date < start
                  and it.kind == "refund" and it.amount > 0] if month else []
    eligible = [*historical, *in_month]
    errors = list(prior["errors"])
    early_refunds = [r for r in rows if start is not None
                     and (r.entry.date - start).days < REFUND_LAG_DAYS
                     and _hk_bank_refund(r.entry)]
    blocked = {id(r) for r in early_refunds} if errors else set()
    readable = (not errors and shot["status"] == "ok"
                and not any(state.get("unreadable", 0) for state in shot["files"].values()))
    plan = match(eligible, rows, history_start=start, root=root, month=month, allow_groups=readable)
    held = [(it, r) for it, r in plan["matched"] if id(r) in blocked]
    plan["matched"] = [(it, r) for it, r in plan["matched"] if id(r) not in blocked]
    plan["unmatched"].extend((it, "history_error") for it, _r in held)
    plan["rows_unmatched"].extend(r for _it, r in held)


    plan["unmatched"] = [(it, why) for it, why in plan["unmatched"]
                         if it in in_month or any(_shot_candidate(it, r, start) for r in rows)]
    candidates = plan["candidates"]
    from core.adapters.account_declaration_file import account_names
    labels = account_names(Path(root)) if root else {}
    reverse = {id(r): [it for it in eligible if r in candidates[id(it)]] for r in rows}
    issues = []
    if incomplete:
        issues.append({"source": shots_mod.CHANNEL, "status": "missing_evidence", "group_id": None,
                       "code": "incomplete_funding", "detail": "请补齐关联账户的账单，或在账户页核对付款账户。"})
    for it, why in plan["unmatched"]:
        if incomplete:
            continue
        bank_facts = [_shot_bank_fact(row, diagnostic=True) for row in candidates[id(it)]]
        issue = _shot_issue(_shot_fact(it), "wallet", why, bank_facts,
                            refund=it.kind == "refund")
        if why == "ambiguous":
            for candidate, row in zip(issue["evidence"]["candidates"], candidates[id(it)]):
                fact = candidate["fact"]
                if label := labels.get(fact["account"]):
                    fact["account_cn"] = label
                if id(row) not in blocked and (token := plan["tokens"].get((id(it), id(row)))):
                    candidate["choice"] = token



            for fact in bank_facts:
                issues.append({**issue, "evidence": {**issue["evidence"], "bank": fact}})
        else:
            issues.append(issue)
    bank_diagnostics = []
    for row in plan["rows_unmatched"]:
        why = "history_error" if id(row) in blocked else "ambiguous" if reverse[id(row)] else "no_candidate"
        fact = _shot_bank_fact(row, diagnostic=True)
        bank_diagnostics.append({"bank": fact, "reason": why,
                                 "candidates": [_shot_fact(it) for it in reverse[id(row)]]})
        if why != "ambiguous":
            issues.append(_shot_issue(fact, "bank", why,
                                      [_shot_fact(it) for it in reverse[id(row)]],
                                      refund=_hk_bank_refund(row.entry)))
    issues.extend({"source": shots_mod.CHANNEL, "status": "missing_evidence",
                   "code": "history_error", "group_id": None, "detail": error["detail"]}
                  for error in errors)
    issues.extend({"source": shots_mod.CHANNEL, "status": "parse_failed",
                   "code": state["code"], "group_id": None,
                   "detail": state.get("detail") or "微信香港截图无法完整读取，请核对原图后重新识别"}
                  for state in shot["files"].values()
                  if state["code"] != "ok" or state.get("unreadable", 0))
    reclassified = 0
    group_by_row = {id(row): group for _item, row, group in plan["group_assignments"]}
    grouped_items = {id(item) for item, _row, _group in plan["group_assignments"]}
    if apply:
        proofs = _refund_original_proofs([it for it in items if id(it) not in grouped_items], [*shot["docs"], *prior["docs"]],
                                         {**shot["files"], **prior["files"]}, month) if not errors else {}
        for it, r in plan["matched"]:
            new = enriched_entry(r.entry, it, it.refs[0], config)
            if id(r) in group_by_row:
                new = _group_entry(new, group_by_row[id(r)],
                                   _member(_shot_bank_fact(r), bank=True)[0]["member_id"],
                                   _member(_shot_group_fact(it))[0]["member_id"])
            elif it.kind == "refund" and it.amount > 0:
                meta = {key: value for key, value in (new.meta or {}).items() if key not in REFUND_PROOF_FIELDS}
                if _month_of(r.entry.date) == month and _hk_bank_refund(r.entry):
                    meta.update(proofs.get(id(it), {}))
                new = new._replace(meta=meta)
            if [p.account for p in new.postings] != [p.account for p in r.entry.postings]:
                reclassified += 1
            r.entries[r.index] = new
    src = {
        "files": len(shot_paths),
        "status": shot["status"],
        "items": len(items),
        "in_month": len(in_month),
        "other_month": len(items) - len(in_month),
        "prior_month_refunds": len(historical),
        "history_files": list(prior["files"]),
        "history_errors": errors,
        "history_blocked_banks": len(blocked),
        "partial": sum(d.get("partial", 0) for _n, d in shot["docs"]),
        "unreadable": sum(d.get("unreadable", 0) for _n, d in shot["docs"]),
        "matched": len(plan["matched"]),
        "group_equivalent": len(plan["group_assignments"]),
        "unmatched": len(plan["unmatched"]),
        "ambiguous": sum(1 for _i, why in plan["unmatched"] if why == "ambiguous"),
        "rows_total": len(rows),
        "rows_unmatched": len(plan["rows_unmatched"]),
        "unmatched_items": [
            {"date": it.date.isoformat(), "time": it.time,
             "amount": f"{it.amount:+.2f}", "kind": it.kind,
             "ref": it.refs[0], "refs": list(it.refs), "reason": why,
             "wallet": _shot_fact(it),
             "candidates": [_shot_bank_fact(r, diagnostic=True) for r in candidates[id(it)]]}
            for it, why in sorted(plan["unmatched"],
                                  key=lambda x: (x[0].date, x[0].time))],
        "unmatched_banks": bank_diagnostics,
    }
    if apply:
        src["reclassified"] = reclassified
    if shot["status"] != "ok":
        src["detail"] = shot["detail"]
    return {"version": VERSION, "month": month,
            "sources": {shots_mod.CHANNEL: src},
            "files": {**shot["files"], **prior["files"]}, "issues": issues,
            "groups": plan["groups"]}


def _write_report(rep, *, path=...):
    p = os.environ.get(REPORT_ENV) if path is ... else path
    if not p:
        return
    try:
        Path(p).write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        print(f"[贴合] 报告写不进去（不影响提取）：{exc}", file=sys.stderr)


def make_hook(config, registry, *, shot_parser=None, root=None, month=..., report_path=..., collect=None):
    """Combine evidence in the current importer run."""
    cid_of = {id(imp): cid for cid, imp, _v in registry}

    def hook(extracted, existing_entries):
        shots = [fn for fn, _e, _a, imp in extracted
                 if getattr(imp, "enrichment", False)]
        wallet_evidence = [item
                           for fn, _entries, _account, imp in extracted
                           for item in (imp.wallet_evidence_for(fn)
                                        if hasattr(imp, "wallet_evidence_for")
                                        else ())]
        active = os.environ.get("LEDGER_MONTH") if month is ... else month
        target = target_month(shots, month=active) if shots else active
        ledger_root = root if root is not None else _input_root([fn for fn, _e, _a, _i in extracted])
        groups = [(cid_of.get(id(imp)), ents)
                  for _fn, ents, _a, imp in extracted
                  if not getattr(imp, "enrichment", False)]
        rep = run_all(shots, groups, wallet_evidence, target,
                      config=config, apply=True, root=ledger_root, shot_parser=shot_parser)
        if rep is None:
            return extracted
        # 调试级（F-77 ①）：同一句已由编排器 `close_month.write_enrich_report`
        # 打成普通级阶段行，子进程这一行只给排障看。标记与逐行加前缀的实现
        # 由任务日志契约维护（`LOG_DEBUG_PREFIX` = "[debug] "），这里不抄字面量
        from core.contracts.run_logging import debug_lines
        print(debug_lines(f"[贴合] {summary_line(rep)}"), file=sys.stderr)
        if collect is not None:
            collect(rep)
        _write_report(rep, path=report_path)
        return extracted

    return hook
