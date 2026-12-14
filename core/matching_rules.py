"""Matching, transfer and reversal rules for already identified transactions."""
from core.domain import review_decisions
from core.application.saved_review import decisions_in, queue_decisions, saved_queue
from core.contracts import queue_identity
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from core.adapters.extract_sections import extracted_sources
from core.contracts.source_formats import with_sources

from core.journal.core.data import Transaction
from core.journal.core.number import MISSING

from core.contracts.period import month_window
from core.domain.cashflow import is_cash
from core.account_declarations import cash_of
from core.matching_facts import (cash_leg, statement_card_credit, TRANSFER_WINDOW_DAYS, REVERSAL_TAG, REVERSAL_PAIR_KEY,
                                 MERGE_SOURCES_KEY, MERGE_ROUND_KEY, UNCATEGORIZED)

# ── 账单侧：内存重提取（与 reconcile.py 原实现同源）──────────────


# ── 记录构建：postings → 按账户分组的可配对记录 ──────────────────


def keyed_postings(pairs, start, end, cash):
    """postings → `{账户: [记录]}`，记录含 serial 与 (日期,币种,金额) 退化键。

    从 `scripts/reconcile.py` 原样迁入，算法与记录形状逐字节保留。

    `cash` = 现金类科目集合（`cash_of(root)` 或 `cashflow.cash_accounts()`）。
    **没有默认值**：取空集会让配对静默地一条都不出，而 `pair()` 会如实
    报告「两侧都没有记录」——一份看上去很干净的体检报告。

    **v2 唯一的形状变化**：每条记录多挂一个 `entry`（产生该 posting 的
    `Transaction` 引用），供 `merge_plan()` 把「配上的两个 posting」抬回
    「配上的两笔分录」。既有消费者（`pair()`/`findings()`/`_fmt_record()`/
    `reconcile.render()`）都按键名取值，多一个键不影响任何一处；
    `_fmt_record()` 也**必须**继续只挑那五个键——`entry` 不是 YAML-safe 的。
    """
    by_acct = defaultdict(list)
    for src, e in pairs:
        if not (start <= e.date < end):
            continue
        serial = str((e.meta or {}).get("serial", "")).strip("\t ").strip()
        for p in e.postings:
            # `p.units is MISSING` = 省略金额的自动配平腿。提取产物是用
            # `parser.parse_file()` **未过账**读进来的（见
            # `close_month.parse_extracted`），省略腿此刻还没被补出金额，
            # 拿它取 `.currency` 当场 AttributeError。省略腿落在**非现金**
            # 科目上时被后半句挡住，所以这条路一直没炸；一旦省略腿落在
            # 现金科目上（销户卡的转账对手方、众安投资股息的入账腿）
            # 就会把整个 extract 阶段打断。没有金额的腿本来也配不了对，
            # 与 `None` 同样跳过。
            if (p.units is None or p.units is MISSING or p.units.number is MISSING
                    or p.units.currency is MISSING
                    or not is_cash(p.account, cash)):
                continue
            by_acct[p.account].append({
                "serial": serial or None,
                "fallback": (e.date, p.units.currency, p.units.number),
                "date": e.date,
                "units": p.units,
                "narration": (e.narration or e.payee or "")[:42],
                "tags": " ".join(sorted(e.tags)) if e.tags else "",
                "src": src,
                "entry": e,
            })
    return by_acct


# ── 两轮配对：serial 精确轮 → (日期,币种,金额) 退化轮 ────────────


def _consume(a, b, key):
    """按 key 在两侧做多重集抵销，返回 `(a 残余, b 残余, 配对列表)`。

    `a_rest`/`b_rest` 的计算逻辑与 `reconcile.py` 原 `_consume` 逐字节相同
    （先按 key 数一遍 b，再扫 a 消耗、扫 b 剔除已耗用的前 N 个）——新增的
    第三个返回值只是顺带把「触发消耗的 a 记录」与「被剔除的 b 记录」按
    各自出现顺序配对，供 `pair()` 统计已配对笔数，不影响残余判定。
    """
    cb = Counter()
    for r in b:
        cb[key(r)] += 1
    a_rest, matched, a_by_key = [], Counter(), defaultdict(list)
    for r in a:
        k = key(r)
        if k is not None and cb[k] > 0:
            cb[k] -= 1
            matched[k] += 1
            a_by_key[k].append(r)
        else:
            a_rest.append(r)
    b_rest, pairs = [], []
    a_iters = {k: iter(v) for k, v in a_by_key.items()}
    for r in b:
        k = key(r)
        if k is not None and matched[k] > 0:
            matched[k] -= 1
            pairs.append((next(a_iters[k]), r))
        else:
            b_rest.append(r)
    return a_rest, b_rest, pairs


def pair(bill_recs, book_recs):
    """两轮配对：serial 精确轮 → (日期,币种,金额) 多重集退化轮。

    与 `scripts/reconcile.py` 原 `diff_account` 算法逐字节同源（serial 优先、
    退化轮多重集抵销）；额外把两轮里配上的记录收进 `matched`——原实现只
    关心残余，配对痕迹在这里补全，供 `findings()` 统计「已配对」笔数。

    入参 `bill_recs`/`book_recs`：单个账户的记录列表（`keyed_postings()`
    产出的形状，即 `{serial, fallback, date, units, narration, tags, src,
    entry}`）。

    返回 `{matched, matched_serial, matched_fallback, bill_only, ledger_only,
    amount_mismatch}`：
      matched          `[(账单记录, 账本记录), ...]`，两轮任一轮配上
      matched_serial   其中**精确轮**（serial 相符且金额一致）配上的那些
      matched_fallback 其中**退化轮**（(日期,币种,金额) 多重集）配上的那些
      bill_only        账单有·账本无（疑似漏并账/被误删）
      ledger_only      账本有·账单无（`#prebooked`/手工补录属正常，或疑似多记）
      amount_mismatch  `[(账单记录, 账本记录), ...]`，同流水号但金额不一致
                       （组合支付按实扣调整的典型痕迹）

    `matched` 的内容与次序**逐字节保持原状**（先精确轮、后退化轮）；
    `matched_serial`/`matched_fallback` 只是把它拆成两半另开两个键——
    合并改写入账只敢吃精确轮那一半（见 `merge_plan()`），而 `findings()`
    只关心总数，两个消费者各取所需，不必各自再判一次「这是哪一轮配上的」。
    """
    book_by_serial = defaultdict(list)
    for r in book_recs:
        if r["serial"]:
            book_by_serial[r["serial"]].append(r)
    bill_rest, amount_mismatch, matched, matched_ids = [], [], [], set()
    for r in bill_recs:
        cand = book_by_serial.get(r["serial"]) if r["serial"] else None
        if cand:
            b = cand.pop()
            matched_ids.add(id(b))
            if r["fallback"] != b["fallback"]:
                amount_mismatch.append((r, b))
            else:
                matched.append((r, b))
        else:
            bill_rest.append(r)
    book_rest = [r for r in book_recs if id(r) not in matched_ids]
    serial_pairs = list(matched)
    bill_rest, book_rest, fallback_pairs = _consume(
        bill_rest, book_rest, lambda r: r["fallback"])
    matched += fallback_pairs
    return {
        "matched": matched,
        "matched_serial": serial_pairs,
        "matched_fallback": fallback_pairs,
        "bill_only": bill_rest,
        "ledger_only": book_rest,
        "amount_mismatch": amount_mismatch,
    }


# ── 跨源同笔合并：账本级政策 matching.merge ───────────────────────
#
# 产品语义：同一笔钱在两份账单里各出现一次时，入账**折成一笔**，
# metadata 挂双来源，并进审核队列等人确认。
#
# 只作用于**尚未入账的月份**：合并发生在「提取产物 → 入队/并账」这一步，
# 已结账月的月文件、reports/ 归档、archives/extracts/ 留档一个字节都不动
# （留档刻意留的是**合并前的原始提取产物**——事实层要的是证据，不是结论）。

DEFAULT_MERGE_MODE = "exact"
#: 已实现的取值。写别的值会被 `config/policy.py:validate()` 的枚举闸拒绝
#: （「提供一个假的旋钮比不提供更坏」）——新增取值必须先有分支再上枚举。
MERGE_MODES = ("off", "exact")
MERGE_TAG = "merged"

#: beangulp 的 extract 产物按账单文件分节，节头形如 `**** <文件绝对路径>`。


def _booking_key(e):
    """入账效果指纹：日期 + (科目, 金额, 成本, 价格) 多重集。

    合并**只允许发生在这一层完全相同的两笔之间**——也就是说合并永远不会
    改动任何科目、任何金额、任何方向，它只是把重复的那一笔拿掉、把来源
    记全。两侧分类不一致（比如两次导出之间学过新规则）时宁可不合并、
    维持今天的行为（两笔都入账、由队列与体检报告去暴露），也不去替用户
    在两个科目之间做选择——那就是「机器代劳」了。
    """
    # Beancount 金额含币种，Decimal 按精确数值比较。保留未补腿、成本批次与
    # 价格的原始类型，不经过字符串、舍入或会受当前精度影响的 normalize。
    return e.date, Counter((p.account, p.units, p.cost, p.price) for p in e.postings)


def merge_plan(pairs, month, cash, mode=DEFAULT_MERGE_MODE):
    ""

































    if mode == "off":
        return {"merges": [], "skipped": []}
    start, end = month_window(month)
    by_acct = keyed_postings(pairs, start, end, cash)
    order = {id(e): i for i, (_s, e) in enumerate(pairs)}

    proposals, seen = [], set()
    for acct in sorted(by_acct):
        by_src = defaultdict(list)
        for r in by_acct[acct]:
            by_src[r["src"]].append(r)
        srcs = sorted(s for s in by_src if s)
        for i, sa in enumerate(srcs):
            for sb in srcs[i + 1:]:
                for ra, rb in pair(by_src[sa], by_src[sb])["matched_serial"]:
                    ea, eb = ra["entry"], rb["entry"]
                    if ea is eb:
                        continue                  # 同一笔的两条腿，不是两笔
                    k = (id(ea), id(eb))
                    if k in seen:
                        continue                  # 同两笔在多个账户上都配上
                    seen.add(k)
                    proposals.append({
                        "account": acct,
                        "serial": ra["serial"],
                        "primary": ea,
                        "duplicate": eb,
                        "sources": (sa, sb),
                        "order": (order.get(id(ea), 0), order.get(id(eb), 0)),
                    })
    proposals.sort(key=lambda p: (p["order"], p["account"], p["serial"] or ""))

    merges, skipped, by_primary, absorbed = [], [], {}, set()
    for p in proposals:
        ea, eb = p["primary"], p["duplicate"]
        note = {"serial": p["serial"], "account": p["account"],
                "sources": list(p["sources"])}
        if _different_wallet_instances(ea,eb,*p['sources']):
            skipped.append({**note,'reason':'wallet-instance-conflict'})
            continue
        if id(eb) in absorbed or id(eb) in by_primary or id(ea) in absorbed:
            skipped.append({**note, "reason": "already-merged"})
            continue
        if _booking_key(ea) != _booking_key(eb):
            skipped.append({**note, "reason": "postings-differ"})
            continue
        m = by_primary.get(id(ea))
        if m is None:
            m = {"account": p["account"], "serial": p["serial"],
                 "primary": ea, "duplicates": [], "sources": [p["sources"][0]]}
            by_primary[id(ea)] = m
            merges.append(m)
        m["duplicates"].append(eb)
        if p["sources"][1] not in m["sources"]:
            m["sources"].append(p["sources"][1])
        absorbed.add(id(eb))
    return {"merges": merges, "skipped": skipped}


def _merged_entry(e, m, queue_flag=True, round_name="serial"):
    """主条目 → 挂双来源的合并条目。**金额、科目、方向一个字节不动。**

    `round_name` 落进 `merged_round`：`serial`（精确轮，同一流水号在两份
    账单里各出现一次）或 `transfer`（自己账户间划转的两侧账单，见
    `transfer_plan()`）。消费方（队列文件 `items[].merge.round`、契约
    §3 `GET /api/queue/<月>`）按它区分「凭什么判定是同一笔」。
    """
    meta = dict(e.meta or {})
    meta[MERGE_SOURCES_KEY] = " + ".join(m["sources"])
    meta[MERGE_ROUND_KEY] = round_name
    tags = set(e.tags or ())
    tags.add(MERGE_TAG)
    if queue_flag:
        # 入账仍经用户确认（产品主干：机器不代劳）——打上复核标记，
        # `close_month.scan_items` 据此把它收进审核队列的 confirm 类。
        tags.add("confirmation-needed")
    return e._replace(meta=meta, tags=frozenset(tags))


def apply_plan(pairs, merges, queue_flag=True, round_name="serial"):
    """按计划折叠：`[(来源, 交易)]` → `[(来源, 交易)]`，次序保持。

    `queue_flag=False` 供 `findings()` 的账单侧使用——那一侧只是为了把
    「两条账单记录」折成「一条」好跟账本对拎，不该凭空长出复核标记。
    """
    if not merges:
        return list(pairs)
    rewrite = {id(m["primary"]): m for m in merges}
    drop = {id(d) for m in merges for d in m["duplicates"]}
    out = []
    for src, e in pairs:
        m = rewrite.get(id(e))
        if m is not None:
            from core.source_membership import join
            merged = _merged_entry(e, m, queue_flag, round_name)
            if m.get('bank_receipt'):
                # The destination is only a hint until the opposite bank receipt is proved.
                debit, counter = merged.postings
                merged = merged._replace(postings=[debit, counter._replace(account=m['target'])])
            out.append((src, join(merged, m["duplicates"])))
        elif id(e) not in drop:
            out.append((src, e))
    return out


def merge_notes(plan):
    """合并计划 → 供调用方原样打印的诊断文案（本模块**零打印**）。"""
    notes = []
    for m in plan["merges"]:
        e = m["primary"]
        notes.append(
            f"·· 跨源同笔合并 {e.date} {e.narration or e.payee or ''} "
            f"（serial {m['serial']}）：{' + '.join(m['sources'])} "
            f"→ 折成一笔，已进审核队列待确认")
    for s in plan["skipped"]:
        why = ("两侧入账科目/金额不一致，维持各记一笔"
               if s["reason"] == "postings-differ"
               else "该笔已参与别的合并，维持原样")
        notes.append(f"！跨源同笔未合并（serial {s['serial']}，"
                     f"{' + '.join(s['sources'])}）：{why}")
    return notes



























#: 划转决定的字段名（`items[].decision` / `overrides` 共用，schema 见
#: `core/queue.py`）——匹配层与队列层引同一个名字，不许各写一遍字面量。
TRANSFER_FIELD = "transfer_account"
#: 已确认为划转的分录标签（`close_month.apply_decisions` 打）
TRANSFER_TAG = "transfer"

#: 待分类兜底科目——「这一腿还没被认定」的两种形态之一（另一种是省略金额的
#: 自动配平腿）。字面量与 `close_month.UNCATEGORIZED` 同源，改一处要改两处。


def _is_open_leg(p):
    """这一腿「还没被认定」：落在待分类科目上，或省略金额等着配平。"""
    return (p.units is None or p.units is MISSING
            or p.account in UNCATEGORIZED)


def _other_legs(e, leg):
    return [p for p in e.postings if p is not leg]


def _counter_key(e, leg):
    """本笔除资金腿之外那些腿的科目多重集（判「两侧对手科目是否一致」）。"""
    return tuple(sorted(p.account for p in _other_legs(e, leg)))


def _bank_transfer_leg(source, txn, owners, *, credit):
    from core.instance_config import bank_statement
    from core.wise_topup_transfers import plain_leg
    meta = txn.meta or {}
    leg = plain_leg(txn, credit)
    return (leg is not None and txn.postings[1].account in UNCATEGORIZED
            and not {'refund', 'reversal', 'transfer', 'durable'}.intersection(txn.tags or ())
            and not meta.get('merged_round') and not meta.get('manual_source_link')
            and (not credit or meta.get('bank_transfer_receipt') is True)
            and bank_statement(source, txn, owners))


def reciprocal_transfer_plan(pairs, decisions, txn_ids, window_days=TRANSFER_WINDOW_DAYS):
    """Compare independently declared opposing transfers without retiring either source record."""
    from core.wise_topup_transfers import funding_row
    by_route = defaultdict(list)
    rows = {}
    for (source, txn), tid in zip(pairs, txn_ids, strict=True):
        choice = decisions.get(tid) or {}
        target = choice.get(TRANSFER_FIELD)
        leg = cash_leg(txn)
        if (not source or funding_row(txn) or not isinstance(target, str) or not target.startswith("Assets:")
                or leg is None or not leg.account.startswith("Assets:") or leg.account == target
                or len(txn.postings) != 2 or not isinstance(leg.units.number, Decimal)
                or not leg.units.number.is_finite() or not leg.units.number
                or any(p.cost is not None or p.price is not None for p in txn.postings)
                or {"reversal", "durable", "prepaid-service"}.intersection(txn.tags or ())
                or (txn.meta or {}).get("manual_source_link")
                or (txn.meta or {}).get("merged_round") == "transfer"
                or any(choice.get(k) for k in ("account", "repayment", "refund", "borrowing",
                                               "prepaid", "external_purpose", "durable"))):
            continue
        other, = _other_legs(txn, leg)
        if other.units is not None and other.units is not MISSING and (
                other.units.currency != leg.units.currency
                or other.units.number != leg.units.number.copy_negate()):
            continue
        route = leg.account, target, leg.units.currency, leg.units.number < 0
        by_route[route].append(tid)
        rows[tid] = dict(route=route, source=source, date=txn.date,
                         amount=leg.units.number, account=leg.account)

    txn_by_id = {key: txn for key, (_, txn) in zip(txn_ids, pairs)}
    neighbors, exact = {}, {}
    for tid, row in rows.items():
        origin, target, currency, outgoing = row["route"]
        candidates = [other for other in by_route.get((target, origin, currency, not outgoing), ())
                      if rows[other]["source"] != row["source"]
                      and abs((rows[other]["date"] - row["date"]).days) <= window_days]
        if any((txn_by_id[key].meta or {}).get("payment_method") == "N26" for key in (tid, *candidates)):
            from core import n26_reconciliation as n26
            current = txn_by_id[tid]
            candidates = [key for key in candidates if not (n26.bank_row(current) or n26.bank_row(txn_by_id[key]))
                          or (current.date.replace(day=1) == txn_by_id[key].date.replace(day=1)
                              and all(n26.transfer_row(t) for t in (current, txn_by_id[key]) if n26.bank_row(t))
                              and n26.compatible_receipts(current, txn_by_id[key])
                              and n26.compatible_receipts(txn_by_id[key], current))]
        neighbors[tid] = candidates
        exact[tid] = [other for other in candidates
                      if rows[other]["amount"] == row["amount"].copy_negate()]
    matched = {}
    for tid, candidates in exact.items():
        if len(candidates) == 1 and exact[candidates[0]] == [tid]:
            other = candidates[0]
            primary = tid if rows[tid]["amount"] < 0 else other
            matched[tid] = {"primary": primary, "other": other,
                            "sources": sorted((rows[tid]["source"], rows[other]["source"]))}

    def amount_fact(key):
        row = rows[key]
        return {"date": row["date"].isoformat(), "account": row["account"],
                "amount": str(row["amount"]), "currency": row["route"][2]}

    conflicts = {}
    for tid, candidates in neighbors.items():
        remaining = [other for other in candidates if other not in matched]
        if tid in matched or not remaining:
            continue
        other = remaining[0]
        distinct = (len(remaining) == 1 and
                    [key for key in neighbors[other] if key not in matched] == [tid])
        delta = rows[tid]["amount"] + rows[other]["amount"]
        conflicts[tid] = {
            "current": amount_fact(tid),
            "counterparts": [amount_fact(key) for key in remaining],
            **({"difference": str(delta.copy_abs())} if distinct and delta else {}),
        }
    return matched, conflicts


def transfer_plan(pairs, decisions, txn_ids, window_days=TRANSFER_WINDOW_DAYS,
                  *, cash=frozenset(), n26_owners=(), bank_owners=None):
    ""

































    order = {id(e): i for i, (_s, e) in enumerate(pairs)}
    ids = {id(e): tid for (_s, e), tid in zip(pairs, txn_ids)}
    legs = {id(e): cash_leg(e) for _s, e in pairs}

    def has_decision(e):
        """Any human judgment protects the candidate, even when not resolved."""
        return review_decisions.has_decision(decisions.get(ids[id(e)]) or {})

    decided = {id(e): has_decision(e) for _s, e in pairs}

    from core.wise_topup_transfers import funding_row
    targets, mapped, bank_hints = {}, set(), set()
    reciprocal, conflicts = reciprocal_transfer_plan(pairs, decisions, txn_ids, window_days)
    for _src, e in pairs:
        dec = decisions.get(ids[id(e)]) or {}
        if (funding_row(e) or statement_card_credit(e) or ids[id(e)] in reciprocal or ids[id(e)] in conflicts
                or (e.meta or {}).get("merged_round") == "transfer"):
            targets[id(e)] = ""
            continue
        target = str(dec.get(TRANSFER_FIELD) or "").strip()
        # Keeping the mapped bank facts confirmed does not change their nature.
        # Financial reclassification/repayment/purpose/durable decisions do.
        mapping_decision = {k:v for k,v in dec.items()
                            if k not in ("confirmed","note","decided_on","prev_account")}
        hint = (e.meta or {}).get('own_transfer_target')
        if (hint and (target == hint or not review_decisions.has_decision(mapping_decision))
                and _bank_transfer_leg(_src, e, bank_owners, credit=False)
                and hint != e.postings[0].account and is_cash(hint, cash) and is_cash(e.postings[0].account, cash)):
            target = hint
            mapped.add(id(e))
            bank_hints.add(id(e))
        targets[id(e)] = target

    from core import n26_reconciliation as n26
    bank_accounts = {legs[id(e)].account for _, e in pairs if n26.transfer_row(e) and legs[id(e)]}
    for _, txn in pairs:
        leg = legs[id(txn)]
        if (not leg or (txn.meta or {}).get("merged_round") == "transfer" or targets[id(txn)] or decided[id(txn)] or n26.bank_row(txn)
                or len(txn.postings) != 2):
            continue
        other, = _other_legs(txn, leg)
        if (other.account in bank_accounts and leg.units.currency == "EUR"
                and n26.transfer_counter(txn, other.account, "EUR", n26_owners)):
            targets[id(txn)] = other.account
            mapped.add(id(txn))
    candidates, claims = {}, Counter()
    for src_a, ea in pairs:
        la, target = legs[id(ea)], targets[id(ea)]
        raw = []
        if src_a and target and la is not None:
            for src_b, eb in pairs:
                lb = legs[id(eb)]
                if (eb is ea or not src_b or src_b == src_a or lb is None or statement_card_credit(eb)
                        or (eb.meta or {}).get("merged_round") == "transfer"
                        or lb.account != target
                        or lb.units.currency != la.units.currency
                        or lb.units.number != -la.units.number
                        or abs((eb.date - ea.date).days) > window_days):
                    continue
                if n26.bank_row(eb) or n26.bank_row(ea):
                    bank, peer = (eb, ea) if n26.bank_row(eb) else (ea, eb)
                    if (not n26.transfer_row(bank) or not n26.compatible_receipts(bank, peer)
                            or (bank is eb and not n26.unclassified_bank_transfer(bank))
                            or (bank is ea and any(p.account not in UNCATEGORIZED for p in _other_legs(peer, lb)))
                            or ea.date.replace(day=1) != eb.date.replace(day=1)):
                        continue
                # Funding receipts are matched after both original decisions are
                # available. A cash amount alone cannot identify a Wise top-up.
                if funding_row(ea) or funding_row(eb):
                    continue
                if id(ea) in bank_hints and not _bank_transfer_leg(src_b, eb, bank_owners, credit=True):
                    continue
                if id(ea) in mapped and ea.date.replace(day=1) != eb.date.replace(day=1):
                    continue
                raw.append(eb)
                claims[id(eb)] += 1
        candidates[id(ea)] = raw

    merges, skipped, absorbed, primaries = [], [], set(), set()
    for src_a, ea in pairs:
        target = targets[id(ea)]
        if not target or not src_a:
            continue
        la = legs[id(ea)]
        if la is None or id(ea) in absorbed:
            continue

        raw, usable = candidates[id(ea)], []
        for eb in raw:
            lb = legs[id(eb)]
            if id(eb) in absorbed or id(eb) in primaries or decided[id(eb)]:
                continue
            if not all(_is_open_leg(p) for p in _other_legs(eb, lb)):
                continue
            if id(ea) in mapped and (
                    len(eb.postings) != 2
                    or any(p.account not in UNCATEGORIZED for p in _other_legs(eb, lb))
                    or any(p.cost is not None or p.price is not None for p in eb.postings)):
                continue
            usable.append(eb)

        note = {"account": la.account, "amount": str(la.units),
                "target": target, "sources": [src_a]}
        if not raw:
            continue                       # 对面账单还没传/根本没有——常态
        if not usable:
            skipped.append({**note, "sources": sorted({src_a} | {
                s for s, e in pairs if e in raw}),
                "reason": "transfer-side-decided"})
            continue
        if len(usable) > 1 or ((id(ea) in mapped or any(n26.bank_row(e) for e in (ea, *usable))) and (
                len(raw) > 1 or any(claims[id(e)] > 1 for e in usable))):
            skipped.append({**note, "sources": sorted({src_a} | {
                s for s, e in pairs if e in usable}),
                "reason": "transfer-ambiguous"})
            continue
        eb = usable[0]
        src_b = next(s for s, e in pairs if e is eb)
        merges.append({"account": la.account, "serial": None,
                       "primary": ea, "duplicates": [eb],
                       "sources": sorted({src_a, src_b}),
                       "target": target,
                       **({'bank_receipt': True} if id(ea) in bank_hints else {}),
                       "order": (order[id(ea)], order[id(eb)])})
        primaries.add(id(ea))
        absorbed.add(id(eb))
    merges.sort(key=lambda m: m["order"])
    return {"merges": merges, "skipped": skipped}


def transfer_notes(plan):
    notes = []
    for m in plan["merges"]:
        e = m["primary"]
        notes.append(
            f"·· 划转两侧合并 {e.date} {e.narration or e.payee or ''} "
            f"（{m['account']} ↔ {m['target']}）："
            f"{' + '.join(m['sources'])} → 折成一笔，不重复入账")
    for s in plan["skipped"]:
        why = ("有多笔等额反号的候选，说不死是哪一笔"
               if s["reason"] == "transfer-ambiguous"
               else "对面那笔已被单独决定过")
        notes.append(f"！划转两侧未合并（{s['account']} {s['amount']} → "
                     f"{s['target']}）：{why}，维持各记一笔")
    return notes






























REVERSAL_WINDOW_DAYS = 2






REVERSAL_MARKERS = ("冲正", "reversal", "reversed", "退款", "refund")


def _has_reversal_marker(e):
    text = f"{e.payee or ''} {e.narration or ''}".lower()
    return any(k.lower() in text for k in REVERSAL_MARKERS)


def _same_merchant(marked, plain):
    """同商户判据：payee 相等且非空，**或**冲正侧摘要包含原侧摘要。

    第二条是给 payee 恒空的渠道用的（ZA 结单没有独立商户列，商户就写在
    摘要里；冲正那条是「原摘要 + 渠道印的冲正字样」）。反过来不成立：
    原侧摘要包含冲正侧摘要没有意义，那说明两条根本不是一对。
    """
    pa, pb = (marked.payee or "").strip(), (plain.payee or "").strip()
    if pa and pa == pb:
        return True
    na = (marked.narration or "").strip()
    nb = (plain.narration or "").strip()
    return bool(nb) and nb in na


def _different_wallet_instances(left,right,left_source='',right_source=''):
    """Only new instances add a boundary; legacy matching is unchanged."""
    def new_id(entry):
        meta=entry.meta or {}
        return meta.get('source_account_id') if meta.get('source_instance_version')==2 else None
    a,b=new_id(left),new_id(right)
    if not a and not b:
        return False
    if a and b:
        return a!=b
    other,source=(right,right_source) if a else (left,left_source)
    from core.application import channel_catalogue as channels
    name=Path(str(source or (other.meta or {}).get('filename',''))).name
    provider,_=channels.owner_of(name)
    if provider is None and name.lower().endswith('.csv'):
        for ext in ('.xlsx','.pdf'):
            candidate,_=channels.owner_of(name.rsplit('.',1)[0]+ext)
            if candidate and candidate['id'] in channels.MULTIPLE_WALLETS:
                provider=candidate
                break
    return bool(provider and provider['id'] in channels.MULTIPLE_WALLETS)


def reversal_plan(pairs, window_days=REVERSAL_WINDOW_DAYS):
    """同账户消费冲正对的互冲标注计划。

    `pairs` `[(来源文件名, Transaction), ...]`（来源在这里不参与判据——
    冲正对天然来自**同一份**账单，与跨源合并正相反）。

    返回 `{"pairs": [{"account", "amount", "marked", "plain"}], "skipped": [...]}`。
    `marked` 是带冲正标记的那条，`plain` 是被冲的原消费。判据见本节注释。
    """
    legs = {id(e): cash_leg(e) for _s, e in pairs}
    taken = set()
    out, skipped = [], []
    for _s, em in pairs:
        if id(em) in taken or statement_card_credit(em) or not _has_reversal_marker(em):
            continue
        lm = legs[id(em)]
        if lm is None:
            continue
        cands = []
        for _s2, ep in pairs:
            if ep is em or id(ep) in taken or statement_card_credit(ep) or _has_reversal_marker(ep):
                continue
            if _different_wallet_instances(em,ep,_s,_s2):
                continue
            lp = legs[id(ep)]
            if lp is None or lp.account != lm.account:
                continue
            if (lp.units.currency != lm.units.currency
                    or lp.units.number != -lm.units.number):
                continue
            if abs((ep.date - em.date).days) > window_days:
                continue
            if _counter_key(ep, lp) != _counter_key(em, lm):
                continue
            if not _same_merchant(em, ep):
                continue
            cands.append(ep)
        if not cands:
            continue
        note = {"account": lm.account, "amount": str(lm.units),
                "narration": em.narration or em.payee or ""}
        if len(cands) > 1:
            skipped.append({**note, "reason": "reversal-ambiguous"})
            continue
        ep = cands[0]
        taken.add(id(em))
        taken.add(id(ep))
        out.append({"account": lm.account, "amount": str(lm.units),
                    "marked": em, "plain": ep})
    return {"pairs": out, "skipped": skipped}


def apply_reversals(pairs, plan, txn_ids):
    ""






    if not plan["pairs"]:
        return list(pairs)
    ids = {id(e): tid for (_s, e), tid in zip(pairs, txn_ids)}
    mate = {}
    for p in plan["pairs"]:
        mate[id(p["marked"])] = ids[id(p["plain"])]
        mate[id(p["plain"])] = ids[id(p["marked"])]
    out = []
    for src, e in pairs:
        other = mate.get(id(e))
        if other is None:
            out.append((src, e))
            continue
        meta = dict(e.meta or {})
        meta[REVERSAL_PAIR_KEY] = other
        tags = set(e.tags or ())
        tags.add(REVERSAL_TAG)
        # 互冲对不再需要人工定夺——复核标记就地摘掉，否则
        # `scan_items` 的 confirm 分支照样把它收进队列
        tags.discard("confirmation-needed")
        out.append((src, e._replace(meta=meta, tags=frozenset(tags))))
    return out


def reversal_notes(plan):
    notes = []
    for p in plan["pairs"]:
        notes.append(f"·· 消费冲正互冲 {p['account']} {p['amount']}"
                     f"（{p['marked'].date}）：两笔照入序时账并标注互冲，"
                     f"不进确认队列")
    for s in plan["skipped"]:
        notes.append(f"！冲正对未互冲（{s['account']} {s['amount']}"
                     f" {s['narration'][:24]}）：有多个等额反号候选，"
                     f"维持各自进队列")
    return notes


def merge_extracted(root, month, path, txns, mode, cash=None, *, memberships=None,
                    decisions=None, bind_published=True, source_reads):
    """`ledger/extracted-<月>.bean` → 合并后的交易列表。**唯一实现。**

    三个消费者共用本函数：`close_month.stage_extract`（生成审核队列）、
    `close_month.stage_apply`（并账写月文件）、`core/queue_api.extracted_txns`
    （队列页读同一份提取产物）。三处看到的交易列表必须逐笔相同，否则
    `core/queue.py:txn_ids()` 的「第几笔」分岔，人工决定静默错位。

    `path` 是提取产物路径（读它的 `****` 分节头判来源），`txns` 是同一份
    文件 `parse_extracted()` 出来的交易（调用方已经解析过，不重复解析）。

    `cash` 缺省 = `cash_of(root)`（现金类科目按 cn_l1 从**该账本**派生）。
    调用方手上已经有这个集合时传进来，省一次账本读。

    **三道，次序固定**（三个消费者必须看到逐笔相同的列表，次序一变
    「第几笔」就分岔）：

      ① 跨源同笔精确轮（`merge_plan`）——同一 serial 在两份账单里各一条；
      ② 消费冲正互冲（`reversal_plan`）——同账户等额反号 + 冲正标记，两笔
         都留着、打互冲标注、不进队列；
      ③ 自己账户间划转两侧合并（`transfer_plan`）——依据用户的划转决定
         或明确的银行收款账号，把有匹配证据的对面账单折进来，防重复入账。

    ②③ 都要用条目 id：本函数在**每一道之前**用 `queue_identity.txn_ids()` 对当前
    列表整批发号（发号只依赖交易本身的日期/金额/商户/摘要，而 ①②③ 一个
    字节都不改这四样，所以幸存条目的 id 逐道稳定）。

    返回 `{mode, txns, merges, skipped, notes, reversals, reversal_skipped,
    transfer_merges, transfer_skipped}`。
    """
    from core.contracts.identity import reject_reserved
    from core.source_membership import attach, members
    reject_reserved(txns)
    if any(members(txn) for txn in txns):
        raise ValueError("raw extraction cannot contain internal identity members")
    if memberships is None and bind_published:
        from core.source_identity_index import published_memberships
        memberships = published_memberships(root, month, path, txns, source_reads=source_reads)
    if memberships is not None:
        txns = [attach(txn, records) for txn, records in zip(txns, memberships, strict=True)]
    cash = cash_of(root) if cash is None else cash
    review = saved_queue(root, month)
    if decisions is None:
        decisions = decisions_in(review)
    # 跨文件同指纹组先按 (来源文件名, 行号) 摆正（F-78 ①，见
    # `queue_identity.order_collisions`）：发号次序因此与 beangulp 的分节次序脱钩。
    # 放在**三道之前**——三道里的 `txn_ids` 与最终列表必须是同一份编号
    pairs = queue_identity.order_collisions(with_sources(txns, extracted_sources(path)))
    from core import investment_sources
    pairs = investment_sources.reconcile(root, month, pairs, decisions, source_reads=source_reads)

    from core import n26_reconciliation, n26_link_records
    pairs, explicit_merges, deferred, reserved = n26_link_records.fold(
        root, month, pairs, decisions, path=path, reads=source_reads, cash=cash,
        days=TRANSFER_WINDOW_DAYS, review=review)
    if explicit_merges:
        pairs = apply_plan(pairs, explicit_merges, queue_flag=False, round_name="transfer")
    pairs = n26_reconciliation.reconcile_authored(root, month, pairs, decisions,
                queue_identity.txn_ids([t for _, t in pairs]), cash=cash, reads=source_reads,
                days=TRANSFER_WINDOW_DAYS, reserved=reserved)
    matchable = [(s, t) for s, t in pairs if id(t) not in reserved] if reserved else pairs
    plan = merge_plan(matchable, month, cash, mode)
    pairs = apply_plan(pairs, plan["merges"])

    rev = reversal_plan([(s, t) for s, t in pairs if id(t) not in reserved] if reserved else pairs)
    pairs = apply_reversals(pairs, rev, queue_identity.txn_ids([e for _s, e in pairs]))

    n26_owners = (n26_reconciliation.other_owned_accounts(root, cash, source_reads)
                  if any(n26_reconciliation.transfer_row(t) for _, t in pairs) else ())
    transfer_ids = dict(zip((id(e) for _s,e in pairs),
                            queue_identity.txn_ids([e for _s,e in pairs])))
    matchable = [(s, t) for s, t in pairs if id(t) not in reserved] if reserved else pairs
    bank_owners = None
    if any((t.meta or {}).get('own_transfer_target') for _, t in matchable):
        from core.instance_config import statement_owners
        bank_owners = statement_owners(root)
    tplan = transfer_plan(matchable, decisions, [transfer_ids[id(t)] for _, t in matchable],
                          cash=cash, n26_owners=n26_owners, bank_owners=bank_owners)
    covered_by = {transfer_ids[id(duplicate)]: {
                    "group_id": transfer_ids[id(merge["primary"])],
                    "round": "transfer", "sources": list(merge["sources"])}
                  for merge in tplan["merges"] for duplicate in merge["duplicates"]}
    pairs = apply_plan(pairs, tplan["merges"], round_name="transfer")

    return {
        "mode": mode,
        "txns": [e for _s, e in pairs],
        "merges": plan["merges"],
        "skipped": plan["skipped"],
        "reversals": rev["pairs"],
        "reversal_skipped": rev["skipped"],
        "transfer_merges": tplan["merges"],
        "transfer_skipped": tplan["skipped"],
        "covered_by": covered_by,
        "bridge_reserved": {tid for (_, t), tid in zip(pairs, queue_identity.txn_ids([t for _, t in pairs]), strict=True)
                            if id(t) in reserved} if reserved else set(),
        "deferred_bridge_receipts": deferred,
        "notes": (merge_notes(plan) + reversal_notes(rev)
                  + transfer_notes(tplan)),
    }
