"""Read-only original-expense references and original-currency refund capacity.

Callers hold write_lock across merge, validation and persistence/apply. ``doc``
is the FULL merged queue for ``month``, replacing its on-disk decisions. No
ledger, registry, OCR cache or lock file is created by this module.
"""
from core.contracts import queue_identity
from core.domain import queue_business, review_decisions
from core.domain.source_transaction import txn_basis as _txn_basis
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from core.journal.core import data

from core import review_inputs
from core.domain import decision_rules as decision_model
from core.contracts import archive_paths
from core.contracts.errors import RefundLinkError
from core.domain.refund_reference import _leg, _posted_ref
from core.refund_scope import _cached, document, invalidate_read_scope, live_source, read_scope
from core.queue_projection import project, read_inputs
from core.approved_financial_facts import records_for

__all__ = ["RefundLinkError", "candidates_payload", "resolve_original",
           "read_scope", "invalidate_read_scope"]

STALE = "refund_source_stale"
CAPACITY = "refund_capacity_conflict"
_MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])\Z")
_retention_sources = ContextVar('refund_retention_sources',default={})
_FIELD = "refund.original"
_approved_live_months = ContextVar('approved_restatement_live_months', default=frozenset())
_PROOF_FIELDS = ("refund_original_date", "refund_original_time", "refund_original_amount",
                 "refund_original_merchant", "refund_original_source",
                 "refund_original_source_sha256", "refund_requested_amount")
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?\Z")
_PROOF_AMOUNT = re.compile(r"([0-9]+(?:\.[0-9]+)?) ([A-Z][A-Z0-9]*)\Z")




@contextmanager
def approved_restatement_scope(months):
    """Professional replay only: preview the corrected current refund month.

    Earlier closed originals still use their newly issued archives. Normal API
    readers never enter this scope and retain all existing revision checks.
    """
    token=_approved_live_months.set(frozenset(_month(m) for m in months))
    try:
        with read_scope():yield
    finally:_approved_live_months.reset(token)



def _month(value, field="month"):
    if not isinstance(value, str) or not _MONTH.fullmatch(value):
        raise RefundLinkError("月份格式应为 YYYY-MM", field)
    return value


def _number(value):
    if isinstance(value, (bool, float)):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number.copy_abs() if number.is_finite() and number else None


def _merchant_key(value):
    """Stable merchant key; generic platform/refund boilerplate is not a merchant."""
    from config.rules import generic_refund_keyword
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    if not text.strip() or generic_refund_keyword(text):
        return ""
    key = "".join(ch for ch in text if not ch.isspace()
                  and not unicodedata.category(ch).startswith("P"))
    return "" if key == "unknown" else key


def _merchant_match(left, right):
    a, b = _merchant_key(left), _merchant_key(right)
    if not a or not b:
        return "none"
    if any(len(value)==1 and re.fullmatch(r"[\u3400-\u4dbf\u4e00-\u9fff]",value) for value in (a,b)):
        return "none"
    if a == b:
        return "exact"
    shorter, longer = sorted((a, b), key=len)
    threshold = 2 if re.fullmatch(r"[\u3400-\u4dbf\u4e00-\u9fff]+",shorter) else 3
    if len(shorter) >= threshold and shorter in longer:
        return "similar"
    return "none"


def _match_basis(candidate, refund_amount, refund_currency, refund_payee):
    amount, currency = _number(candidate.get("original_amount")), candidate.get("original_currency")
    same_amount = (refund_amount is not None and amount is not None
                   and refund_currency == currency and refund_amount == amount)
    merchant = _merchant_match(candidate.get("payee"), refund_payee)
    reasons = []
    if same_amount:
        reasons.append("退款与原支出原币金额完全一致")
    if merchant == "exact":
        reasons.append("商户名称一致")
    elif merchant == "similar":
        reasons.append("商户名称相近")
    return {"same_original_amount": same_amount, "merchant": merchant, "reasons": reasons}


def _money(txn):
    ""
    leg = _leg(txn)
    if leg is None:
        return None, None
    meta = txn.meta or {}
    if "fx_amount" in meta or "fx_ccy" in meta:
        amount, currency = _number(meta.get("fx_amount")), meta.get("fx_ccy")
        if not amount or not isinstance(currency, str) or not currency.strip():
            return None, None
        return amount, currency.strip()
    return leg.units.number.copy_abs(), leg.units.currency



def _shape(txn, rows, direction):
    if txn is None or len(txn.postings) != 2:
        return False
    item = decision_model.item_of(txn)
    c = decision_model.context(item, txn)
    if not c["safe_counter"] or c["direction"] != direction:
        return False
    row = rows.get(c["source_account"], {})
    if ((direction == "in" and not row.get("available"))
            or row.get("structural") or row.get("technical")
            or row.get("role") not in ("asset", "liability")):
        return False
    if row["role"] == "asset":
        currencies = row.get("transfer_currencies", [])
        if currencies == [] or (currencies is not None and c["currency"] not in currencies):
            return False
    if row.get("currencies") and c["currency"] not in row["currencies"]:
        return False
    meta = txn.meta or {}
    return not (meta.get("merged_round") not in (None, "", "serial")
                or (meta.get("merged_sources") and meta.get("merged_round") != "serial")
                or meta.get("reversal_pair") or "reversal" in (txn.tags or ()))


def _category(account, rows, currency):
    row = rows.get(account, {})
    return bool(account != "Expenses:Uncategorized" and row.get("role") == "expense"
                and row.get("available") and not row.get("structural")
                and not row.get("technical")
                and (not row.get("currencies") or currency in row["currencies"]))


def _name(rows, account):
    row = rows.get(account, {})
    return row.get("cn_l2") or row.get("cn_l1") or row.get("name") or account



def _same_applied_source(projected, posted, *, cleared_tags=()):
    """Compare source facts across posting's source and confirmation annotations.

    The category and all other original facts still have to agree. If a user
    edits the booked original, or fresh extraction changes its facts, the
    provisional reference must become stale instead of silently trusting the
    old queue. The queue remains the reference source for an unchanged open
    month, so ordinary apply does not invalidate the human's selection.
    """
    from core import source_membership
    # Beancount does not serialize internal member IDs. Still compare them if
    # both representations carry evidence; keep them in saved source revisions.
    if source_membership.members(projected) and not source_membership.members(posted):
        projected = source_membership.without_members(projected)
    before, after = _txn_basis(projected), _txn_basis(posted)
    after["meta"].pop("source_file", None)
    before["tags"] = [tag for tag in before["tags"]
                      if tag not in cleared_tags or tag in after["tags"]]
    return before == after


def _revision(basis):
    encoded = json.dumps(basis, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _proof_amount(value):
    match = _PROOF_AMOUNT.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    number = _number(match[1])
    return (number, match[2]) if number is not None else None


def _image_reference(value, month=None):
    """Normalize upload references only; never accept arbitrary filesystem paths."""
    if not isinstance(value, str) or not value or "\\" in value:
        return None
    parts = value.split("/")
    if len(parts) == 1 and month is not None:
        parts = ["imports", month, value]
    if (len(parts) != 3 or parts[0] != "imports" or not _MONTH.fullmatch(parts[1])
            or parts[2] in ("", ".", "..") or ":" in parts[2]
            or Path(parts[2]).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp")):
        return None
    return "/".join(parts)


class _Context:
    def __init__(self, root, month, entry_id, txn, doc, *, files, selected=None):
        self.files = files
        self.root, self.month, self.entry_id = Path(root).resolve(), _month(month), entry_id
        if not isinstance(entry_id, str) or not entry_id:
            raise RefundLinkError("请提供退款确认项编号", "entry_id")
        self.rows = _cached(("catalog", self.root), lambda: review_inputs.account_catalog(self.root,policy_files=files.policy_files,approved_records=records_for(self.root,read_approved=self.files.approved_document)))
        self.months = sorted(set(_cached(("months", self.root),
            lambda: files.known_months(self.root))) | {month})
        self.sources, self.docs, self.projections, self.posted = {}, {}, {}, {}
        self.document_keys = {}
        for m in self.months:
            def source_of(m=m):
                if live_source(self.root,m):return self.root,None,None
                retained=_retention_sources.get().get((str(self.root),m))
                if retained:
                    return (archive_paths.inputs_root(self.root,m,retained),retained,
                            self.files.manifest(self.root,m,retained))
                if m in _approved_live_months.get() or not self.files.closed(self.root,m):
                    return self.root, None, None
                archive = self.files.latest_archive(self.root,m)
                if archive is None:
                    raise RefundLinkError("已结月份缺少定稿归档，无法核验原单或历史额度", _FIELD, STALE)
                return (archive_paths.inputs_root(self.root, m, archive), archive,
                        self.files.manifest(self.root,m,archive))
            source, archive, manifest = _cached(("source", self.root, m, _approved_live_months.get(),
                                               _retention_sources.get().get((str(self.root),m)),
                                               live_source(self.root,m)), source_of)
            self.sources[m] = (source, archive, manifest)
            override_doc=document(self.root,m)
            # These are immutable inputs here; project() owns its detached working copy.
            override = doc if m == month and doc is not None else override_doc
            self.docs[m] = (override if override is not None else
                            _cached(("doc", source, m), lambda: self.files.saved_queue(source,m)))
            self.document_keys[m] = (source, m, _revision(override) if override is not None else None)
            self.posted[m] = _cached(("posted", source, m), lambda: self.files.posted(source,m))
        projection = self.projection(month)
        txns = dict(zip(queue_identity.txn_ids(projection["txns"]), projection["txns"]))
        items = {i.get("id"): i for i in projection["doc"].get("items") or []}
        self.refund = txn if txn is not None else txns.get(entry_id)
        if entry_id not in items or self.refund is None or (txn is not None and queue_identity.txn_id(txn) != queue_identity.base_id(entry_id)):
            raise RefundLinkError("没有这一退款确认项，请重新读取确认队列", "entry_id", "not_found")
        if f"{self.refund.date:%Y-%m}" != month or not _shape(self.refund, self.rows, "in"):
            raise RefundLinkError("仅支持安全的现金入向退款确认项", "refund", "unsupported_source")
        if items[entry_id].get("covered_by"):
            raise RefundLinkError("此资金事项已被主笔覆盖", "refund", "unsupported_source")
        self.originals, self.original_txns = {}, {}
        self.original_identities = set()
        self.queue_aliases, self.posted_aliases = {}, {}
        self.targets = None
        self.recommendation_day = (self.refund.meta or {}).get("refund_original_date")
        if selected is not None:
            # A save needs the selected original and every original already
            # occupying capacity. Screenshot recommendations also compare all
            # potential originals on the date explicitly named by their proof.
            self._records = self._linked_records()
            self.targets = {selected}
            for ref, _ in self._records.values():
                if isinstance(ref, dict) and isinstance(ref.get("month"), str) and isinstance(ref.get("entry_id"), str):
                    self.targets.add((ref["month"], ref["entry_id"]))
        self._collect_originals()
        self.recommended_original = self._recommendation()

    def projection(self, month):
        _month(month)
        if month not in self.projections:
            source = self.sources[month][0]
            def calculate():
                inputs = read_inputs(source, month, self.docs[month], policy_files=self.files.policy_files,
                                     source_reads=self.files.source_reads)
                if inputs.parse_error:
                    raise RefundLinkError("原提取来源无法读取，请重新识别", _FIELD, STALE)
                return project(source, month, self.docs[month], policy_files=self.files.policy_files,
                               source_files=self.files, inputs=inputs)
            self.projections[month] = _cached(("project", *self.document_keys[month]), calculate)
        return self.projections[month]

    def _collect_originals(self):
        for m in self.months:
            if m > self.month:
                continue
            targets = {entry for month, entry in self.targets if month == m} if self.targets is not None else None
            recommendation_month = isinstance(self.recommendation_day, str) and self.recommendation_day[:7] == m
            source, archive, manifest = self.sources[m]
            source_rows = (_cached(("catalog", source), lambda: review_inputs.account_catalog(source,policy_files=self.files.policy_files,approved_records=records_for(source,read_approved=self.files.approved_document)))
                           if archive else self.rows)
            # A prior month can contain refunds saved with its provisional
            # queue revision. Count those links against its posted original
            # only if its effective inputs and posting still agree.
            use_queue = not archive and (m == self.month or live_source(self.root,m))
            queue_targets = set()
            if archive or (m < self.month and self.posted[m]):
                for item in self.docs[m].get("items") or []:
                    refund = (item.get("decision") or {}).get("refund")
                    ref = refund.get("original") if isinstance(refund, dict) else None
                    if isinstance(ref, dict) and ref.get("month") == m:
                        queue_targets.add(ref.get("entry_id"))
                for txn in self.posted[m].values():
                    ref = _posted_ref(txn)
                    if ref and ref.get("month") == m:
                        queue_targets.add(ref.get("entry_id"))
            projected = self.projection(m) if use_queue or queue_targets else None
            if targets is not None and not targets and not recommendation_month:
                continue
            if targets is not None and recommendation_month:
                for tid, txn in self.posted[m].items():
                    if str(txn.date) == self.recommendation_day:
                        targets.add(tid)
                if projected is not None:
                    targets.update(tid for tid, txn in zip(queue_identity.txn_ids(projected["txns"]), projected["txns"])
                                   if str(txn.date) == self.recommendation_day)
            queue_originals = {}
            if projected is not None:
                items = {i.get("id"): i for i in projected["doc"].get("items") or []}
                for tid, txn in zip(queue_identity.txn_ids(projected["txns"]), projected["txns"]):
                    if not use_queue and tid not in queue_targets:
                        continue
                    if targets is not None and tid not in targets:
                        continue
                    item = items.get(tid, {})
                    if item.get("covered_by"):
                        continue
                    decision = item.get("decision") or {}
                    override = review_decisions.overrides(self.docs[m]).get(tid) or {}
                    raw_basis = _txn_basis(txn)
                    # A learned rule may reclassify the extracted expense
                    # before a saved human decision is replayed. The category
                    # from the old confirmation item is the original audit
                    # basis; only that derived account may be normalized.
                    # Amount, currency, merchant, date, source metadata and
                    # every other posting property still participate in the
                    # revision and can make the old reference stale.
                    old_counter = (item.get("refund_basis_counter_account")
                                   or item.get("counter_account"))
                    if (review_decisions.has_decision(decision) and isinstance(old_counter, str)
                            and old_counter.startswith("Expenses:")):
                        funding_leg = _leg(txn)
                        for index, posting in enumerate(txn.postings):
                            if posting is not funding_leg and posting.account.startswith("Expenses:"):
                                raw_basis["postings"][index]["account"] = old_counter
                    if (decision.get("durable") is True or any(decision.get(k) for k in
                            ("transfer_account", "refund", "borrowing", "repayment", "external_purpose"))
                            or override.get("transfer_account")):
                        continue
                    category = override.get("account") or decision.get("account")
                    if decision.get("durable") is False and not category:
                        category = "Expenses:Shopping"
                    reason = None
                    if category:
                        try:
                            decision_model.validate({**decision_model.item_of(txn),
                                "reason": item.get("reason"), "decision": {**decision, "account": category}},
                                self.rows, txn=txn)
                        except decision_model.DecisionError:
                            reason = "原支出类别决定无效，请先确认原支出"
                    if item.get("reason") == "durable-confirm" and not category and decision.get("durable") is not False:
                        reason = "原支出尚未确认是否资本化，请先确认原支出"
                    cleared_tags = ()
                    posted = self.posted[m].get(tid)
                    if posted is not None and {"confirmation-needed", "durable"}.intersection(
                            (txn.tags or frozenset()) - (posted.tags or frozenset())):
                        kind = queue_business.decision_kind(item, source_rows, txn, override)
                        if kind in ("account", "expense"):
                            cleared_tags = ("confirmation-needed", "durable")
                        elif kind in ("confirmed", "rule"):
                            cleared_tags = ("confirmation-needed",)
                    if category and not reason:
                        leg = _leg(txn)
                        txn = txn._replace(postings=[p if p is leg else p._replace(account=category)
                                                     for p in txn.postings])
                    queue_originals[tid] = (txn, {"decision": decision, "override": override,
                        "raw": raw_basis, "rule": item.get("rule_classification"),
                        "reason": item.get("reason")}, reason, cleared_tags)
            # Prefer the same-month queue reference when the booked and
            # extracted transactions agree on the original facts.
            same_posted = {tid for tid, (txn, _extra, _reason, cleared_tags) in queue_originals.items()
                           if tid in self.posted[m]
                           and _same_applied_source(txn, self.posted[m][tid], cleared_tags=cleared_tags)}
            # A completed, current apply must account for every extracted bill
            # in its month block. If a booked amount changed, txn_id changes as
            # well; without this guard the old queue ID would still look like
            # an independent, selectable original. A stale extraction or an
            # interrupted apply keeps the queue authoritative for recovery.
            posted_current = (m == self.month and not archive and bool(self.posted[m])
                              and self.files.current_posting(source,m,self.docs[m]))
            for tid, txn in self.posted[m].items():
                if targets is not None and tid not in targets:
                    continue
                if tid in same_posted:
                    original, extra, reason, cleared_tags = queue_originals[tid]
                    if cleared_tags and (use_queue or tid in queue_targets):
                        # Preserve the posted version older readers emitted after
                        # confirmation tags were cleared by apply.
                        previous = self._add(m, tid, txn, "posted", None,
                                             {"manifest": None}, source_rows, alias=True)
                        if previous:
                            self.posted_aliases[(m, tid)] = previous
                    if use_queue:
                        continue
                    if tid in queue_targets:
                        provisional = self._add(m, tid, original, "queue", None,
                                                extra, source_rows, reason, alias=True)
                        if provisional:
                            self.queue_aliases[(m, tid)] = provisional
                self._add(m, tid, txn, "as_issued" if archive else "posted",
                          archive, {"manifest": manifest}, source_rows)
            if not use_queue:
                continue
            for tid, (txn, extra, reason, _cleared_tags) in queue_originals.items():
                if posted_current and tid not in self.posted[m]:
                    continue
                if tid in self.posted[m] and tid not in same_posted:
                    continue
                self._add(m, tid, txn, "queue", None, extra, self.rows, reason)

    def _add(self, month, tid, txn, state, archive, extra, rows, reason=None, *, alias=False):
        if ((month, tid) == (self.month, self.entry_id)
                or not _shape(txn, rows, "out")):
            return
        leg = _leg(txn)
        counter = next(p for p in txn.postings if p is not leg)
        if not counter.account.startswith("Expenses:"):
            return



        self.original_identities.add((month, tid))
        if txn.date > self.refund.date:
            return
        amount, currency = _money(txn)
        original_currency_source = None
        wise_source_issue = None
        if (txn.meta or {}).get("payment_method") == "Wise":
            from core import wise_original_currency as wise_source
            provider_name = txn.meta["payment_method"]
            record = None
            refund_currency = _money(self.refund)[1]
            if currency != refund_currency:
                if not hasattr(self,"_wise_doc"):
                    self._wise_doc,self._wise_active,self._wise_issue = _cached(("wise-source",self.root,self.month),
                        lambda:wise_source.candidate_snapshot(self.root,self.month))
                wise_source_issue = self._wise_issue
                if not wise_source_issue:
                    record = wise_source.supplemental(self.root, self.month,
                        {"month":month,"entry_id":tid}, txn, refund_currency,
                        doc=self._wise_doc,active=self._wise_active)
            if record is not None:
                amount = _number(record["original_money"]["amount"])
                currency = record["original_money"]["currency"]
                extra = {**extra, "wise_original_currency": wise_source._economic(record)}
                original_currency_source = {"kind":"supplemental","provider":"wise","provider_name":provider_name,
                    "evidence_id":record["id"],"detail":"Wise 原始活动的明确原币金额，经原单身份与实际出资事实核验"}
            elif amount is not None:
                original_currency_source = {"kind":"transaction","provider":"wise","provider_name":provider_name,
                    "evidence_id":None,"detail":"按原交易已确认的原币或同币结算金额核验"}
        category = counter.account if _category(counter.account, rows, leg.units.currency) else None
        if category and not _category(category, self.rows, _leg(self.refund).units.currency):
            reason = reason or "原费用类别当前不可用于本笔退款币种"
        if not category:
            reason = reason or "原支出没有明确有效的费用类别，请先确认原支出"
        elif amount is None:
            reason = reason or "原件缺少可核验的原币金额"
        row = {k: rows.get(category, {}).get(k) for k in
               ("role", "currencies", "available", "structural", "technical")}
        ref = {"month": month, "entry_id": tid,
               "basis_revision": _revision({"month": month, "entry_id": tid, "state": state,
                   "archive": archive, "txn": _txn_basis(txn), "category": row, **extra})}
        anchored=self.files.anchored_reference(self.sources[month][0],month,tid,txn,category,amount,currency)
        if anchored:ref=anchored
        if alias:
            return ref
        self.originals[(month, tid)] = {"original": ref, "source_state": state, "archive": archive,
            "date": str(txn.date), "payee": txn.payee or "", "narration": txn.narration or "",
            "account": leg.account, "account_cn": _name(rows, leg.account),
            "amount": str(leg.units.number.copy_abs()), "currency": leg.units.currency,
            "original_amount": str(amount) if amount is not None else None,
            "original_currency": currency, "category": category,
            "original_currency_source": original_currency_source,
            **({"_wise_source_issue":wise_source_issue} if wise_source_issue else {}),
            "category_cn": _name(rows, category) if category else None,
            "refunded_amount": None, "remaining_amount": None,
            "selectable": not reason, "reason": reason,
            "recommended": False, "recommendation_reason": None}
        self.original_txns[(month, tid)] = txn

    def _recommendation(self):
        """Consume extraction's annotated-row proof; never infer a new link.

        Funding equality is a recommendation constraint only. Manual selection
        remains available across accounts. Unknown category never suppresses a
        uniquely proven recommendation, and recommendation never grants capacity.
        """
        meta = self.refund.meta or {}
        if (meta.get("enriched_from") != "wechathk_shot"
                or not all(isinstance(meta.get(k), str) and meta[k].strip() for k in _PROOF_FIELDS)):
            return None
        source = _image_reference(meta["refund_original_source"])
        digest = meta["refund_original_source_sha256"]
        when, clock = meta["refund_original_date"], meta["refund_original_time"]
        try:
            if date.fromisoformat(when).isoformat() != when:
                return None
        except ValueError:
            return None
        amount = _proof_amount(meta["refund_original_amount"])
        requested = _proof_amount(meta["refund_requested_amount"])
        funding = _leg(self.refund)
        merchant = meta["refund_original_merchant"].strip()
        if (source is None or not _TIME.fullmatch(clock)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                or amount is None or requested is None
                or requested != (funding.units.number, funding.units.currency)
                or requested[1] != amount[1] or requested[0] > amount[0]
                or (self.refund.payee or "").strip() != merchant
                or self.files.proof_image_hash(self.root,source) != digest.lower()):
            return None
        matches = []
        for identity, candidate in self.originals.items():
            original_meta = self.original_txns[identity].meta or {}
            original_clock = original_meta.get("time")
            if original_clock is not None:
                if not isinstance(original_clock, str) or not _TIME.fullmatch(original_clock):
                    continue
                if (clock[:5] != original_clock[:5]
                        or (len(clock) == len(original_clock) == 8 and clock != original_clock)):
                    continue
            if (candidate["date"] == when and candidate["account"] == funding.account
                    and (Decimal(candidate["amount"]), candidate["currency"]) == amount
                    and candidate["payee"].strip() == merchant
                    and original_meta.get("enriched_from") == "wechathk_shot"
                    and _image_reference(original_meta.get("enrich_ref"), identity[0]) == source):
                matches.append(identity)
        return matches[0] if len(matches) == 1 else None

    def _linked_records(self):
        key = ("linked_records", self.root, tuple(self.document_keys.values()))
        return _cached(key, self._read_linked_records)

    def _read_linked_records(self):
        records = {}
        for m in self.months:
            for tid, txn in self.posted[m].items():
                ref = _posted_ref(txn)
                if ref is not None:
                    records[(m, tid)] = (ref, txn)
            projected = None
            for item in self.docs[m].get("items") or []:
                tid = item.get("id")
                if not tid:
                    continue
                identity = (m, tid)
                refund = (item.get("decision") or {}).get("refund") or {}
                if not isinstance(refund, dict):
                    records[identity] = ({}, None)
                    continue
                if "original" not in refund:
                    # A genuine saved decision (including explicit clearing)
                    # supersedes the previously applied copy of this identity.
                    if "decision" in item:
                        records.pop(identity, None)
                    continue
                if projected is None:
                    p = self.projection(m)
                    projected = dict(zip(queue_identity.txn_ids(p["txns"]), p["txns"]))
                records[identity] = (refund["original"], projected.get(tid) or self.posted[m].get(tid))
        return records

    def occupancy(self, candidate, *, exclude_self=False):
        """Deduplicate saved/posted identities; never treat unknowns as zero."""
        if not hasattr(self, "_records"):
            self._records = self._linked_records()
        ref = candidate["original"]
        total = Decimal(0)
        for identity, (original, txn) in self._records.items():
            if exclude_self and identity == (self.month, self.entry_id):
                continue
            if not isinstance(original, dict) or not all(isinstance(original.get(k), str) and original[k]
                    for k in ("month", "entry_id", "basis_revision")):
                return None
            target = (original["month"], original["entry_id"])
            if target != (ref["month"], ref["entry_id"]):


                if target[0] <= self.month and target not in self.original_identities:
                    return None
                continue
            if not _shape(txn, self.rows, "in"):
                return None
            amount, currency = _money(txn)
            if amount is None or currency != candidate["original_currency"]:
                if currency is not None and currency != candidate["original_currency"]:
                    if not hasattr(self,"_mixed_currency_targets"):
                        self._mixed_currency_targets=set()
                    self._mixed_currency_targets.add(target)
                return None
            if original not in (ref, self.queue_aliases.get(target), self.posted_aliases.get(target)):
                return None
            total += amount
        return total

    def matches_reference(self, candidate, reference):
        """Accept an issued alias only when sealed with this refund.

        An arbitrary caller cannot use the provisional alias to bypass an
        as-issued reference. A later archive with changed source facts cannot
        form the alias in the first place.
        """
        if candidate["original"] == reference:
            return True
        month = reference["month"]
        identity = (month, reference["entry_id"])
        source, archive, _manifest = self.sources[month]
        posted_alias = self.posted_aliases.get(identity)
        if not archive:
            return reference == posted_alias
        if month != self.month or reference not in (self.queue_aliases.get(identity), posted_alias):
            return False
        sealed = _cached(("doc", source, month), lambda: self.files.saved_queue(source,month))
        item = next((i for i in sealed.get("items") or [] if i.get("id") == self.entry_id), None)
        saved = ((item or {}).get("decision") or {}).get("refund") or {}
        posted = self.posted[month].get(self.entry_id)
        return saved.get("original") == reference or (posted is not None
                and _posted_ref(posted) == reference)

    def candidate(self, candidate, *, for_selection=False):
        result = deepcopy(candidate)
        wise_source_issue = result.pop("_wise_source_issue",None)
        refund_amount, refund_currency = _money(self.refund)
        result["match_basis"] = _match_basis(
            result, refund_amount, refund_currency, self.refund.payee)
        identity = (result["original"]["month"], result["original"]["entry_id"])
        if identity == self.recommended_original:
            result.update(recommended=True,
                          recommendation_reason="原账单的退款申请与本笔到账一致")
        occupied = self.occupancy(result)
        validation_occupied = self.occupancy(result, exclude_self=True)
        # Selecting a replacement supersedes this refund's stale association.
        # All other occupancy must still be proven before a candidate is usable.
        if for_selection and occupied is None:
            occupied = validation_occupied
        current, currency = _money(self.refund)
        if occupied is None or validation_occupied is None:
            detail=("同一原单已有其他币种的退款占用，无法统一额度；请先核对原关联，不能分别使用两种币种额度"
                    if identity in getattr(self,"_mixed_currency_targets",set()) else
                    "历史关联或原币占用无法核验，请核对原关联")
            result.update(selectable=False, reason=detail)
        elif result["original_amount"] is not None:
            remaining = Decimal(result["original_amount"]) - occupied
            result.update(refunded_amount=str(occupied), remaining_amount=str(remaining))
            if current is None:
                result.update(selectable=False, reason="本笔退款原件缺少可核验的原币金额")
            elif currency != result["original_currency"]:
                result.update(selectable=False, reason="退款与原支出缺少一致的原币事实，不能按汇率换算关联")
            elif current > Decimal(result["original_amount"]) - validation_occupied:
                result.update(selectable=False, reason="累计退款超过原支出原币金额或可退额度已变化")
        if wise_source_issue:
            result.update(selectable=False,reason=wise_source_issue)
        return result


def candidates_payload(root, month, entry_id, *, txn=None, doc=None, files):
    """Contract candidate payload, without inference, persistence or OCR."""
    with localcontext() as decimal_context:
        decimal_context.prec = 100
        context = _Context(root, month, entry_id, txn, doc, files=files)
        leg = _leg(context.refund)
        amount, currency = _money(context.refund)
        candidates = [context.candidate(c, for_selection=True) for c in context.originals.values()]
        merchant_rank = {"exact": 2, "similar": 1, "none": 0}
        candidates.sort(key=lambda c: (c["selectable"],
                                       c["match_basis"]["same_original_amount"],
                                       merchant_rank[c["match_basis"]["merchant"]],
                                       c["date"], c["original"]["entry_id"]), reverse=True)
        return {"month": month, "entry_id": entry_id,
                "refund": {"amount": str(leg.units.number.copy_abs()), "currency": leg.units.currency,
                           "date": str(context.refund.date), "account": leg.account,
                           "account_cn": _name(context.rows, leg.account),
                           "original_amount": str(amount) if amount is not None else None,
                           "original_currency": currency},
                "candidates": candidates,
                "detail": None if candidates else "暂无可核验的原支出，请确认原支出或手工声明退款"}


def resolve_original(root, month, entry_id, original, *, txn=None, doc=None, files):
    """Validate stable identity, revision and merged-document refund capacity."""
    if (not isinstance(original, dict) or set(original) != {"month", "entry_id", "basis_revision"}
            or not all(isinstance(v, str) and v for v in original.values())):
        raise RefundLinkError("请原样提交候选的完整原单引用")
    _month(original["month"], "refund.original.month")
    frozen=_frozen_retention_result(root,month,entry_id,original,txn,files=files)
    if frozen is not None:return frozen
    with localcontext() as decimal_context:
        decimal_context.prec = 100
        identity = (original["month"], original["entry_id"])
        context = _Context(root, month, entry_id, txn, doc, files=files, selected=identity)
        base = context.originals.get(identity)
        if base is not None and base.get("_wise_source_issue"):
            raise RefundLinkError(base["_wise_source_issue"],_FIELD,STALE)
        if base is None or not context.matches_reference(base, original):
            raise RefundLinkError("原支出身份或依据已变化，请重新选择原支出", _FIELD, STALE)
        result = context.candidate(base)
        if not result["selectable"]:
            current, currency = _money(context.refund)
            occupied = context.occupancy(base, exclude_self=True)
            if occupied is None:
                code = CAPACITY
            elif current is None or currency != result["original_currency"]:
                code = "currency_mismatch"
            elif base["original_amount"] is not None and current > Decimal(base["original_amount"]) - occupied:
                code = CAPACITY
            else:
                code = STALE
            raise RefundLinkError(result["reason"], _FIELD, code)
        return {"account": result["category"], "original": deepcopy(original),
                "summary": result}


def _plain(value):
    return json.loads(json.dumps(value,ensure_ascii=False,default=str))


def _proof_key(month,entry_id,original):
    return _revision([month,entry_id,original])


def _frozen_retention_result(root,month,entry_id,original,txn,*,files):
    """Only replay an already issued refund, never authorize a live change."""
    root=Path(root).resolve()
    if root.name!='inputs' or not archive_paths.is_archive_name(root.parent.name):return None
    if root.parent.parent.parent.name!='archives':return None
    workspace=root.parents[3];parent_month=root.parent.parent.name;archive=root.parent.name
    proofs = files.retained_proofs(workspace, parent_month, archive)
    proof = proofs.get(_proof_key(month, entry_id, original))
    if not proof:return None
    # The decision and the exact refund cash record must both be the sealed
    # ones. A live root or a newly edited refund cannot consume this proof.
    from core.application.saved_review import recorded_items
    item=next((r for r in recorded_items(root, month) if r.get('id')==entry_id),None)
    if ((item or {}).get('decision') or {}).get('refund',{}).get('original')!=original:
        return None
    posted=txn if txn is not None else files.posted(root,month).get(entry_id)
    if posted is None or _plain(_txn_basis(posted))!=proof['refund_basis']:
        raise RefundLinkError('冻结退款记录与保留依据不同，未应用历史证明',_FIELD,STALE)
    original_txn=files.posted(root,original['month']).get(original['entry_id'])
    if original_txn is None or _plain(_txn_basis(original_txn))!=proof['posted_original_basis']:
        raise RefundLinkError('冻结原支出与保留依据不同，未应用历史证明',_FIELD,STALE)
    return dict(account=proof['summary']['category'],original=deepcopy(original),summary=deepcopy(proof['summary']))
