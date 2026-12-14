"""Verified noncash rewards and one-to-one bank/investment dividend payouts.

Raw source transactions stay unchanged on disk. All queue/apply consumers use
the same projection. Neither a small trade nor zero commission is a reward.
"""
from core.domain import review_decisions
from core.contracts import queue_identity
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from itertools import groupby
from pathlib import Path
import json
import re

from core.journal.core import data

from core.contracts.importer_versions import IMPORTER_VERSIONS
from core.domain.investment_facts import (
    ADOPTED_PURCHASE, REWARD, InvestmentSourceError, cost_number, digest, external_reward_amount, money,
    purchase_reward_records,
)
from core.domain import investment_activities as activities

VERSION = IMPORTER_VERSIONS["investment_sources"]
from core.contracts.source_evidence import INVESTMENT_REWARDS_PATH as PATH

CASH_REBATE = activities.CASH_REBATE
REBATE_PROOF_META = "investment_cash_rebate_proof"
PROGRAM_PROOF_META = "investment_reward_program"


def load(root,month,*,source_reads):
    rows=[];seen=set();references=set()
    records, first = source_reads.investment_rewards(root,month)
    for row in records:
        if not isinstance(row,dict) or not isinstance(row.get('basis'),dict):
            raise InvestmentSourceError('奖励来源确认资料缺少原单依据')
        if not isinstance(row['basis'].get('date'),str):
            raise InvestmentSourceError('奖励来源确认资料缺少原单日期')
        if row.get("kind") == CASH_REBATE:
            reference, account = row.get("activity_reference"), row["basis"].get("cash_account")
            if isinstance(reference, str) and isinstance(account, str):
                key = (account, reference.strip())
                if key in references:
                    raise InvestmentSourceError("同一券商账户的返佣业务引用重复，请核对是否为同一活动记录")
                references.add(key)
        if row['basis'].get('date','')[:7]!=month:continue
        key=digest(row['basis'])
        target=str(row.get('income_account',''))
        opening=row.get('opening') is True
        kind = row.get("kind", REWARD)
        if kind == CASH_REBATE:
            reference, cash = row.get("activity_reference"), row.get("cash_basis")
            confirmation = row.get("confirmation_source")
            try:
                activity_revision = digest([reference, confirmation, row["basis"], cash])
            except (TypeError, ValueError):
                raise InvestmentSourceError("现金返佣的活动依据或日期格式无法核验") from None
            if (opening or not isinstance(reference, str) or not reference.strip() or reference != reference.strip()
                    or not isinstance(cash, dict) or not isinstance(confirmation, str) or not confirmation.strip()
                    or row.get("activity_revision") != activity_revision):
                raise InvestmentSourceError("现金返佣缺少可核验的业务引用或现金来源依据")
        if opening and (not first or month>=first or not target.startswith('Equity:')):
            raise InvestmentSourceError('开账前奖励必须使用已核实的期初权益去向')
        if (row.get('basis_revision')!=key or key in seen
                or row.get('confirmed') is not True
                or kind not in (REWARD, CASH_REBATE)
                or ADOPTED_PURCHASE in row and (row[ADOPTED_PURCHASE] is not True or opening or kind != REWARD)
                or kind == REWARD and not (target.startswith('Equity:') if opening else target.startswith('Income:'))):
            raise InvestmentSourceError('奖励来源确认、原单版本或收入类别无法核验')
        seen.add(key);rows.append(row)
    return rows



def input_dependencies(root,month,*,source_reads):
    # These exact purchase decisions bind to the already adopted source and
    # are replayed by apply. Only other decisions are extraction dependencies.
    rows = [row for row in load(root, month, source_reads=source_reads) if not row.get(ADOPTED_PURCHASE)]
    value = _extraction_revision(rows, reward_programs(root, month, source_reads=source_reads))
    return {"@investment_sources/" + month: value} if value is not None else {}


def _extraction_revision(rows, programs):
    records = sorted(rows, key=lambda r: r["basis_revision"])
    if programs:
        return digest({"records": records, "programs": sorted(programs, key=lambda p: p["id"])})
    return digest(records) if rows else None


def can_replay_legacy_rewards(root, month, accepted, pairs, fingerprints, *, source_reads):
    """Recover the exact accepted dependency before appended, re-playable purchase decisions."""
    rows = [row for row in load(root, month, source_reads=source_reads) if not row.get(ADOPTED_PURCHASE)]
    programs = reward_programs(root, month, source_reads=source_reads)
    decisions = {row["basis_revision"] for row in purchase_reward_records(rows, month)}
    if not rows or rows[-1]["basis_revision"] not in decisions:
        return False
    buys, _ = _statement_candidates(root, month, pairs, source_reads=source_reads, expected=fingerprints)
    counts = Counter(digest(basis) for _, basis in buys)
    while rows:
        last = rows.pop()["basis_revision"]
        if last not in decisions or counts[last] != 1:
            return False
        if _extraction_revision(rows, programs) == accepted:
            return True
    return False


def reward_programs(root, month, *, source_reads):
    programs = []
    for program in source_reads.investment_programs(root):
        if not isinstance(program, dict) or program.get("confirmed") is not True:
            raise InvestmentSourceError("活动识别范围缺少已确认的原件依据")
        fields = ("kind", "label", "cash_account", "start_month", "source_event_id")
        if (not all(isinstance(program.get(key), str) and program[key] for key in fields)
                or program["kind"] not in (CASH_REBATE, REWARD)
                or not isinstance(program.get("source_event"), dict)
                or program["source_event_id"] != digest(program["source_event"])
                or not all(program["source_event"].get(key) == program[key] for key in ("kind", "label", "cash_account"))
                or program["kind"] == REWARD and not str(program.get("income_account", "")).startswith("Income:")
                or not re.fullmatch("[0-9]{4}-[0-9]{2}", program["start_month"])
                or (program.get("end_month") is not None
                    and (not isinstance(program["end_month"], str) or program["end_month"] < program["start_month"]))
                or program.get("id") != digest({key: value for key, value in program.items() if key != "id"})):
            raise InvestmentSourceError("已确认的活动识别范围或版本无法核验")
        if program["start_month"] <= month and (not program.get("end_month") or month <= program["end_month"]):
            programs.append(program)
    return programs


def reward_basis(source,txn,source_sha256):
    stock=[p for p in txn.postings if p.cost is not None and getattr(p.units,'currency',None) and p.units.number>0]
    cash=[p for p in txn.postings if p.cost is None and getattr(p.units,'currency',None)
          and p.units.number<0 and p.account.startswith('Assets:')]
    if len(stock)!=1 or len(cash)!=1:
        raise InvestmentSourceError('奖励原交易缺少唯一证券及原交收金额，请核对来源')
    s,c=stock[0],cash[0]
    if not cost_number(s) or s.cost.currency!=c.units.currency:
        raise InvestmentSourceError('奖励证券原始成本币种无法核验')
    return {'source_file':Path(source).name,'source_sha256':source_sha256,'date':str(txn.date),
        'settlement_date':str((txn.meta or {}).get('settlement_date') or ''),
        'account':s.account,'symbol':s.units.currency,'quantity':money(s.units.number),
        'unit_cost':money(cost_number(s)),'currency':c.units.currency,
        'amount':money(-c.units.number),'cash_account':c.account}


def prior_reward_accounts(root, month, *, source_reads):
    records, _first = source_reads.investment_rewards(root, month)
    return {basis["cash_account"] for row in records if isinstance(row, dict)
            and row.get("confirmed") is True and isinstance((basis := row.get("basis")), dict)
            and isinstance(basis.get("date"), str) and basis["date"][:7] < month
            and isinstance(basis.get("cash_account"), str) and basis["cash_account"].startswith("Assets:")
            and row.get("basis_revision") == digest(basis)}


def funding_review(month, entries, prior_accounts, cash_issues):
    """Review cash gaps without deriving a purchase's purpose or changing funding."""
    from core.contracts.period import month_last_day, month_window
    from core.contracts.source_formats import BALANCE_API_SNAPSHOT, BALANCE_BASIS_META, BALANCE_DERIVED

    start, end = month_window(month)
    closing_day = month_last_day(month).toordinal()
    observed = {(entry.account, entry.amount.currency) for entry in entries if isinstance(entry, data.Balance)
                and closing_day <= entry.date.toordinal() <= closing_day + 7
                and (entry.meta or {}).get(BALANCE_BASIS_META) not in (BALANCE_API_SNAPSHOT, BALANCE_DERIVED)}
    groups = {(item["account"], item["ccy"]): {**item, "trade_ids": set()}
              for item in cash_issues if item["account"] in prior_accounts
              and (item["account"], item["ccy"]) not in observed}
    flows = defaultdict(list)
    for txn in entries:
        if not isinstance(txn, data.Transaction) or txn.date >= end:
            continue
        meta = txn.meta or {}
        priced_buy = (not any(meta.get(key) for key in ("investment_contribution", PROGRAM_PROOF_META, REBATE_PROOF_META))
                      and any(p.cost is not None and getattr(p.units, "currency", None) and p.units.number > 0
                              for p in txn.postings))
        settlement = meta.get("settlement_date")
        when = settlement if isinstance(settlement, date) else txn.date
        for posting in txn.postings:
            units = posting.units
            key = (posting.account, getattr(units, "currency", None))
            if posting.account in prior_accounts and posting.cost is None and key[1] and units.number:
                trade = queue_identity.txn_id(txn) if priced_buy and txn.date >= start and units.number < 0 else None
                flows[key].append((when, units.number, trade))
    proofs = defaultdict(list)
    for account_currency, timeline in flows.items():
        balance = Decimal(0)
        for settled_on, movements in groupby(sorted(timeline, key=lambda flow: flow[0]), key=lambda flow: flow[0]):
            day = list(movements)
            debits = sum((-movement for _, movement, _ in day if movement < 0), Decimal(0))
            # Day-only dates cannot establish the order of receipts and
            # payments. Do not assign a shared short balance to one purchase.
            eligible = balance >= debits
            for _, movement, identifier in day:
                if not identifier:
                    continue
                proofs[(account_currency, identifier)].append({
                    "settled_on": settled_on.isoformat(), "available": money(max(Decimal(0), balance)),
                    "required": money(-movement), "eligible": eligible,
                })
                if not eligible and account_currency in groups:
                    groups[account_currency]["trade_ids"].add(identifier)
            balance += sum((movement for _, movement, _ in day), Decimal(0))
    return groups, {key: rows[0] for key, rows in proofs.items() if len(rows) == 1}


def _scope(root):
    from core.application import account_source_selection as account_sources
    from core.application.channel_catalogue import by_id
    channel = by_id('za_invest')
    bank, cash = set(), set()
    for row in account_sources.valid_assets(root):
        if row.get('channel') == channel['dividend_provider']:
            bank.update(account_sources.asset_accounts(row))
        elif row.get('channel') == channel['id']:
            cash.update(set(account_sources.asset_accounts(row)).intersection(channel['derived_balances']))
    return (bank, next(iter(cash))) if bank and len(cash) == 1 else (None,None)


def _role(source):
    from core.application import channel_catalogue as channels
    owner,_=channels.owner_of(Path(source or '').name)
    return (owner or {}).get('id')


def _protected(txn,decisions):
    d=decisions.get(queue_identity.txn_id(txn)) or {}
    return review_decisions.has_decision({k:v for k,v in d.items() if k not in ('note','confirmed','decided_on','prev_account')})


def cash_credit_basis(source, txn, source_sha256):
    """A separately recorded cash credit available to compare to an activity receipt."""
    if len(txn.postings) != 2 or any(p.cost is not None or p.price is not None for p in txn.postings):
        return None
    cash, other = txn.postings
    units = cash.units
    if (not cash.account.startswith("Assets:") or not other.account.startswith(("Income:", "Expenses:"))
            or not getattr(units, "currency", None) or not units.number.is_finite() or units.number <= 0):
        return None
    if getattr(other.units, "currency", None) and (
            other.units.currency != units.currency or other.units.number != -units.number):
        return None
    return {"source_file": Path(source).name, "source_sha256": source_sha256, "date": str(txn.date),
            "cash_account": cash.account, "currency": units.currency, "amount": money(units.number),
            "transaction_id": queue_identity.txn_id(txn)}


def _statement_candidates(root, month, pairs, *, source_reads, expected):
    """Stable original facts. Neither candidate family is an identified reward."""
    buys, credits, receipts = [], [], {}
    for index, (source, txn) in enumerate(pairs):
        if txn.date.strftime("%Y-%m") != month or _role(source) != "za_invest":
            continue
        name = Path(source).name
        if name not in expected:
            continue
        if name not in receipts:
            receipts[name] = source_reads.investment_receipt(root, month, source, expected[name])
        receipt = receipts[name]
        if receipt != expected[name]:
            raise InvestmentSourceError("已识别的投资结单原件已变化，请更新识别后再核对奖励")
        if any(p.cost is not None for p in txn.postings):
            try:
                basis = reward_basis(source, txn, receipt)
            except InvestmentSourceError:
                continue
            buys.append((index, basis))
        elif basis := cash_credit_basis(source, txn, receipt):
            credits.append((index, basis))
    return buys, credits


def review_candidates(root, month, pairs, *, source_reads, source_fingerprints):
    """Read-only source candidates for matching an independently confirmed activity."""
    pairs = list(pairs)
    if any(_role(source) == "za_invest" and Path(source).name not in source_fingerprints for source, _ in pairs):
        raise InvestmentSourceError("已有识别缺少投资结单原件指纹，请重新识别后再核对奖励")
    purchases, credits = _statement_candidates(root, month, pairs, source_reads=source_reads,
                                               expected=source_fingerprints)
    return {"month": month, "purchases": [basis for _, basis in purchases],
            "cash_credits": [basis for _, basis in credits]}


def confirmed_reward_records(root, month, pairs, candidate_ids, income_account, confirmation_source,
                             *, source_reads, source_fingerprints):
    """Prepare exact noncash records for purchases the user has explicitly confirmed."""
    from core.account_declarations import list_accounts

    ids = list(candidate_ids)
    if (not ids or not all(isinstance(value, str) and value for value in ids) or len(set(ids)) != len(ids)
            or not isinstance(confirmation_source, str) or not confirmation_source.strip()):
        raise InvestmentSourceError("请选择已逐笔明确确认的成交，并记录用户提供的依据")
    pairs = list(pairs)
    buys, _ = _statement_candidates(root, month, pairs, source_reads=source_reads, expected=source_fingerprints)
    found = []
    for identifier in ids:
        matched = [basis for index, basis in buys
                   if identifier in (digest(basis), queue_identity.txn_id(pairs[index][1]))]
        if len(matched) != 1:
            raise InvestmentSourceError("已确认的成交编号缺失或对应多笔原件记录，请核对")
        found.append(matched[0])
    if len({digest(basis) for basis in found}) != len(found):
        raise InvestmentSourceError("同一笔成交只能确认一次")
    target = next((account for account in list_accounts(root) if account["account"] == income_account
                   and account["root"] == "Income" and not account["closed"]
                   and not account["account"].endswith(":Uncategorized")), None)
    if not target or any(basis["date"] < target["date"] or target["currencies"]
                         and basis["currency"] not in target["currencies"] for basis in found):
        raise InvestmentSourceError("奖励收入科目不可用或不接受该原币")
    return [{"basis": basis, "basis_revision": digest(basis), "confirmed": True,
             "income_account": income_account, "confirmation_source": confirmation_source.strip()} for basis in found]


def _cash_rebates(root, month, pairs, records, *, source_reads):
    expected = {}
    for record in records:
        for basis in (record["basis"], record["cash_basis"]):
            name, sha = basis.get("source_file"), basis.get("source_sha256")
            if (not isinstance(name, str) or _role(name) != "za_invest"
                    or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha)
                    or (name in expected and expected[name] != sha)):
                raise InvestmentSourceError("返佣的原始投资结单或文件版本无法核验")
            expected[name] = sha
    purchases, credits = _statement_candidates(root, month, pairs, source_reads=source_reads, expected=expected)
    claimed = set()
    references = set()
    for record in records:
        purchase, credit = record["basis"], record["cash_basis"]
        buys = [index for index, basis in purchases if basis == purchase]
        receipts = [index for index, basis in credits if basis == credit]
        if (len(buys) != 1 or len(receipts) != 1
                or purchase.get("cash_account") != credit.get("cash_account")
                or purchase.get("currency") != credit.get("currency")
                or not (purchase.get("settlement_date") and credit["date"] <= purchase["settlement_date"])
                or {buys[0], receipts[0]} & claimed
                or record["activity_reference"] in references):
            raise InvestmentSourceError("现金返佣无法唯一对应实际入款与购买，请核对原件和活动依据")
        proof = json.dumps(record, ensure_ascii=False, sort_keys=True)
        for role, index in (("purchase", buys[0]), ("credit", receipts[0])):
            source, txn = pairs[index]
            previous = (txn.meta or {}).get(REBATE_PROOF_META)
            if previous is not None and previous != proof:
                raise InvestmentSourceError("已识别返佣与当前活动依据不一致")
            pairs[index] = (source, txn._replace(meta={**(txn.meta or {}), REBATE_PROOF_META: proof,
                                                      "investment_cash_rebate_role": role}))
            claimed.add(index)
        references.add(record["activity_reference"])
    if any(REBATE_PROOF_META in (txn.meta or {}) and i not in claimed for i, (_, txn) in enumerate(pairs)):
        raise InvestmentSourceError("已识别返佣的来源确认缺失，请先核对后再重放")


def program_review(root, month, pairs, *, source_reads, source_fingerprints, decisions=None, hinted=(),
                   funding_gaps=None, funding_proofs=None):
    """Propose exact activity matches, including missing evidence and ambiguity."""
    active = reward_programs(root, month, source_reads=source_reads)
    buys, _ = _statement_candidates(root, month, pairs, source_reads=source_reads, expected=source_fingerprints)
    out, events, issues = list(pairs), [], []
    for index, (source, txn) in enumerate(pairs):
        name = Path(source or "").name
        if name in source_fingerprints and _role(source) == "za_invest" and txn.date.strftime("%Y-%m") == month:
            if event := activities.statement_event(source, txn, source_fingerprints[name]):
                events.append((index, event))
    ids = Counter(event["id"] for _, event in events)
    facts = dict(buys)
    by_buy = {i: {"id": digest(basis), **{key: basis[key] for key in (
        "date", "settlement_date", "symbol", "quantity", "amount", "currency", "source_file")},
        "status": "ordinary", "detail": "结单记录为普通成交，尚无对应活动依据"}
        for i, basis in buys}
    previous_decisions = {row["basis_revision"]: row.get("kind", REWARD)
                          for row in load(root, month, source_reads=source_reads)}
    self_funded = source_reads.investment_self_funded(root, month)
    for i, value in by_buy.items():
        identifier = value["id"]
        if identifier in previous_decisions:
            value.update(status="identified", detail="已保留本笔逐笔确认。")
            if previous_decisions[identifier] == REWARD:
                value["funding_kind"] = REWARD
            continue
        account = facts[i]["cash_account"]
        key = (account, value["currency"]), queue_identity.txn_id(pairs[i][1])
        proof = (funding_proofs or {}).get(key)
        if proof and proof["required"] == value["amount"]:
            value["funding_basis"] = {"account": account, **proof}
        if identifier in self_funded and (value.get("funding_basis") or {}).get("eligible"):
            value.update(funding_kind="self_funded", detail="已入账现金流水覆盖本笔交收。")
    claims = {i: [j for j, event in events if activities.matches(event, basis)] for i, basis in buys}
    destinations = None
    for event_index, event in events:
        programs = [program for program in active if activities.applies(program, event)]
        event["can_confirm"] = ids[event["id"]] == 1 and not programs
        eligible = [i for i, members in claims.items() if event_index in members]
        if any(by_buy[i]["id"] in previous_decisions or by_buy[i]["id"] in self_funded for i in eligible):
            continue
        if not eligible and not programs:
            continue
        if len(programs) != 1 or len(eligible) != 1 or ids[event["id"]] != 1 or len(claims[eligible[0]]) != 1:
            code = "reward_conflict" if programs and (eligible or len(programs) > 1) else "reward_evidence_required"
            status = "ambiguous" if code == "reward_conflict" else "pending_evidence"
            detail = ("活动记录不能唯一对应一笔成交，请核对原件。"
                      if programs else "已有活动候选，请确认是否适用后续月份。")
            issues.append({"code": code, "detail": detail, "event_id": event["id"],
                           "candidate_ids": [by_buy[i]["id"] for i in eligible]})
            for i in eligible:
                by_buy[i].update(status=status, detail=detail, event_id=event["id"])
            continue
        index, program = eligible[0], programs[0]
        source, txn = pairs[index]
        receipt = pairs[event_index][1]
        if any((entry.meta or {}).get(REBATE_PROOF_META) for entry in (txn, receipt)):
            detail = "已保留本笔逐笔确认。"
            by_buy[index].update(status="identified", detail=detail, event_id=event["id"])
            continue
        if _protected(txn, decisions or {}) or _protected(receipt, decisions or {}):
            detail = "本笔已有明确用途决定，活动依据需要先单独核对。"
            by_buy[index].update(status="ambiguous", detail=detail, event_id=event["id"])
            issues.append({"code": "reward_existing_decision", "detail": detail,
                           "event_id": event["id"], "candidate_ids": [by_buy[index]["id"]]})
            continue
        marker = digest([program["id"], event["id"], facts[index]])
        updated = txn
        if event["kind"] == REWARD:
            if destinations is None:
                from core.account_declarations import list_accounts
                destinations = {row["account"]: row for row in list_accounts(root)}
            income = program["income_account"]
            account = destinations.get(income)
            if (not account or account["closed"] or account["date"] > facts[index]["date"]
                    or account["currencies"] and event["currency"] not in account["currencies"]):
                detail = "活动的非现金奖励收入科目不可用，请核对登记。"
                issues.append({"code": "reward_income_unavailable", "detail": detail,
                               "event_id": event["id"], "candidate_ids": [by_buy[index]["id"]]})
                by_buy[index].update(status="pending_evidence", detail=detail, event_id=event["id"])
                continue
            basis = facts[index]
            key = digest(basis)
            confirmation = {"basis": basis, "basis_revision": key, "confirmed": True,
                            "income_account": income, "confirmation_source": "已确认的活动识别范围",
                            "program_id": program["id"], "source_event": event["id"]}
            postings = [p._replace(account=income) if p.account == basis["cash_account"] else p
                        for p in txn.postings]
            updated = txn._replace(postings=postings, meta={**txn.meta, "investment_contribution": REWARD,
                "investment_reward_income": income, "investment_reward_amount": basis["amount"],
                "investment_reward_currency": basis["currency"], "investment_reward_basis": key,
                "investment_reward_proof": json.dumps(confirmation, ensure_ascii=False, sort_keys=True)})
        out[index] = (source, updated._replace(meta={**updated.meta, PROGRAM_PROOF_META: marker,
                                                   "investment_activity_role": "purchase"}))
        out[event_index] = (pairs[event_index][0], receipt._replace(meta={
            **receipt.meta, PROGRAM_PROOF_META: marker, "investment_activity_role": "evidence"}))
        by_buy[index].update(status="identified", detail="已对应唯一的实际活动记录。", event_id=event["id"])
    for key, gap in (funding_gaps or {}).items():
        related = [(i, value) for i, value in by_buy.items()
                   if (facts[i]["cash_account"], facts[i]["currency"]) == key]
        if not related and not gap["trade_ids"]:
            continue
        candidates = [value for i, value in related if value["status"] == "ordinary"
                      and queue_identity.txn_id(pairs[i][1]) in gap["trade_ids"]
                      and not _protected(pairs[i][1], decisions or {})]
        for value in candidates:
            value.update(status="pending_evidence", detail="该笔购股的实际出资或交收依据待核。")
        detail = (f"期末现金缺少独立余额依据，有 {len(candidates)} 笔购股待核实际出资或交收。"
                  if candidates else "期末现金仍有缺口，请核对投资账户的现金流水、交收和余额。")
        issues.append({"code": "investment_reward_funding", "account": gap["account"], "object": gap["display"],
                       "amount": money(gap["amount"]), "currency": gap["ccy"],
                       "detail": detail, "candidate_ids": [value["id"] for value in candidates]})
    hinted = set(hinted)
    for i, value in by_buy.items():
        if value["status"] == "ordinary" and value["id"] not in self_funded and ({value["id"], queue_identity.txn_id(pairs[i][1])} & hinted):
            detail = "此成交已标为待核，现有结单没有足以确认的活动记录。"
            value.update(status="pending_evidence", detail=detail)
            issues.append({"code": "reward_evidence_required", "detail": detail, "candidate_ids": [value["id"]]})
    return out, {"month": month, "events": [event for _, event in events], "candidates": list(by_buy.values()),
                 "issues": issues, "programs": active}


def _replay_program_purchase(txn):
    """Recover the same original funding leg only for a previously proved direct reward."""
    meta = txn.meta or {}
    if not meta.get(PROGRAM_PROOF_META):
        return txn
    clean = {key: value for key, value in meta.items()
             if key not in (PROGRAM_PROOF_META, "investment_activity_role")}
    if meta.get("investment_contribution") != REWARD:
        return txn._replace(meta=clean)
    external_reward_amount(txn)
    record = json.loads(meta["investment_reward_proof"])
    basis = record["basis"]
    postings = [p._replace(account=basis["cash_account"]) if p.account == record["income_account"] else p
                for p in txn.postings]
    clean = {key: value for key, value in clean.items()
             if key != "investment_contribution" and not key.startswith("investment_reward_")}
    return txn._replace(meta=clean, postings=postings)


def reconcile(root,month,pairs,decisions=None,*,scope=None,source_reads):
    """Project exact confirmed rewards and unique same-provider dividend pairs."""
    decisions=decisions or {};evidence=load(root,month,source_reads=source_reads);pairs=list(pairs);used=Counter()
    prior_programs = {i: (txn.meta or {}).get(PROGRAM_PROOF_META) for i, (_, txn) in enumerate(pairs)
                      if (txn.meta or {}).get(PROGRAM_PROOF_META)}
    out = [(source, _replay_program_purchase(txn)) for source, txn in pairs]
    records = [record for record in evidence if record.get("kind", REWARD) == REWARD]
    if not records and any((t.meta or {}).get('investment_contribution') in (REWARD,'opening_reward') for _s,t in out):
        raise InvestmentSourceError('已入账奖励的来源确认已撤回，请先核对后再重放')
    if records:
        from core.account_declarations import list_accounts
        accounts={r['account']:r for r in list_accounts(root)}
        for index,(source,txn) in enumerate(out):
            if _role(source)!='za_invest' or not any(p.cost is not None for p in txn.postings):continue
            if (txn.meta or {}).get('investment_contribution') in (REWARD,'opening_reward'):
                selected=next((r for r in records if r['basis_revision']==txn.meta.get('investment_reward_basis')),None)
                try:proven=json.loads(txn.meta['investment_reward_proof'])
                except (KeyError,TypeError,ValueError):raise InvestmentSourceError('已入账奖励缺少完整来源依据') from None
                if selected is None or digest(proven)!=digest(selected):
                    raise InvestmentSourceError('已入账奖励与当前确认依据不一致')
                basis=selected['basis']
                if source_reads.investment_receipt(root,month,source,basis['source_sha256'])!=basis['source_sha256']:
                    raise InvestmentSourceError('已入账奖励的原件已变化')
                external_reward_amount(txn._replace(meta={**txn.meta,'investment_contribution':REWARD}))
                used[selected['basis_revision']]+=1
                continue
            expected={r['basis']['source_sha256'] for r in records if r['basis']['source_file']==Path(source).name}
            if len(expected)>1:raise InvestmentSourceError('同一奖励结单的确认版本互相冲突')
            if not expected:continue
            basis=reward_basis(source,txn,source_reads.investment_receipt(root,month,source,next(iter(expected),None)));key=digest(basis)
            selected=next((r for r in records if r['basis_revision']==key),None)
            if selected is None:continue
            target=accounts.get(selected['income_account'])
            if (not target or target.get('closed') or target['root']!=('Equity' if selected.get('opening') else 'Income')
                    or (selected.get('opening') and target.get('cn_l1')!='期初权益')
                    or (target.get('currencies') and basis['currency'] not in target['currencies'])):
                raise InvestmentSourceError('奖励收入类别不存在、已停用或不接受原币，请先核对科目')
            if _protected(txn,decisions):raise InvestmentSourceError('已确认奖励与原有用途决定冲突，请先复核该决定')
            postings=[p._replace(account=selected['income_account']) if p.account==basis['cash_account'] else p
                      for p in txn.postings]
            out[index]=(source,txn._replace(postings=postings,meta={**txn.meta,
                'investment_contribution':'opening_reward' if selected.get('opening') else REWARD,'investment_reward_income':selected['income_account'],
                'investment_reward_amount':basis['amount'],'investment_reward_currency':basis['currency'],
                'investment_reward_basis':key,'investment_reward_proof':json.dumps(selected,ensure_ascii=False,sort_keys=True)}))
            used[key]+=1
        if any(used[r['basis_revision']]!=1 for r in records):
            raise InvestmentSourceError('已确认奖励未能与唯一原始交易对应，来源发生变化或存在歧义，请重新核对')
    rebates = [record for record in evidence if record.get("kind") == CASH_REBATE]
    if rebates or any(REBATE_PROOF_META in (txn.meta or {}) for _, txn in out):
        _cash_rebates(root, month, out, rebates, source_reads=source_reads)
    if reward_programs(root, month, source_reads=source_reads):
        selected = {source for source, txn in out if _role(source) == "za_invest"
                    and (txn.meta or {}).get(activities.ZAINV_LABEL)}
        snapshots = {Path(source).name: source_reads.investment_receipt(root, month, source) for source in selected}
        if snapshots:
            out, _ = program_review(root, month, out, source_reads=source_reads,
                                    source_fingerprints=snapshots, decisions=decisions)
    if any((out[i][1].meta or {}).get(PROGRAM_PROOF_META) != marker for i, marker in prior_programs.items()):
        raise InvestmentSourceError("已核实的活动对应关系已有变动，请重新查看保留的来源")
    bank,cash=scope if scope is not None else _scope(root)
    if not bank or not cash:return out
    from core.application.channel_catalogue import by_id
    provider = by_id('za_invest')['dividend_provider']
    bank_accounts = {bank} if isinstance(bank, str) else bank
    banks={};investments={}
    for i,(source,t) in enumerate(out):
        role=_role(source)
        if role == provider:
            match=re.fullmatch(r'Stock Dividend\s+股票分红\s+([A-Z][A-Z0-9.\-]*)\s+[0-9]+',t.narration or '')
            legs=[p for p in t.postings if p.account in bank_accounts and getattr(p.units,'currency',None) and p.units.number>0]
            if not match or len(legs)!=1:continue
            p=legs[0];key=(t.date,match[1],p.units.currency,p.units.number)
            banks.setdefault(key,[]).append(i)
        elif role=='za_invest' and 'Cash Dividend' in (t.narration or '') and (t.meta or {}).get('symbol'):
            legs=[p for p in t.postings if p.account==cash and getattr(p.units,'currency',None) and p.units.number>0]
            if len(legs)!=1:continue
            p=legs[0];key=(t.date,t.meta['symbol'],p.units.currency,p.units.number)
            investments.setdefault(key,[]).append(i)
    for key,indices in banks.items():
        candidates=investments.get(key,[])
        if not candidates:continue
        if len(indices)!=1 or len(candidates)!=1:
            raise InvestmentSourceError('银行和投资结单的股息有多个候选，不能按同额自动合并收益')
        a,b=indices[0],candidates[0];source,t=out[a];other_source,other=out[b]
        if len(t.postings)!=2 or len(other.postings)!=2 or any(p.cost is not None or p.price is not None for p in t.postings+other.postings):continue
        counter=next((p for p in t.postings if p.account not in bank_accounts),None)
        other_counter=next((p for p in other.postings if p.account!=cash),None)
        if not counter or not other_counter or not all(p.account.startswith('Income:') for p in (counter,other_counter)):continue
        if any(_protected(e,decisions) for e in (t,other)):
            raise InvestmentSourceError('同源股息已有独立用途决定，请复核后再统一收益来源')
        out[a]=(source,t._replace(postings=[p._replace(account=cash) if p is counter else p for p in t.postings],
            tags=frozenset(set(t.tags or ())|{'transfer'}),meta={**t.meta,'investment_dividend_link':digest([str(v) for v in key]),
            'investment_dividend_source':Path(other_source).name,'investment_dividend_symbol':key[1]}))
    return out
