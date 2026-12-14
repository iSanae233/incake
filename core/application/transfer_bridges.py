"""Explicit same-review two-hop preview and one atomic review save."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from hmac import compare_digest, digest as mac
from pathlib import Path
import re
from secrets import token_bytes

from core.journal.core.data import Balance
from core.journal.parser import parser

from core import accounts_registry, matching_rules as matching, source_admission
from core.adapters.account_deletion_journal import load_journal
from core.application import corrections, review_commands, saved_review
from core.contracts import queue_identity, request_memo, source_evidence
from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import month_file, queue_path
from core.domain import decision_rules, review_decisions, transfer_bridges as bridge
from core.matching_facts import UNCATEGORIZED, cash_leg
from core.queue_projection import project, read_inputs
from core.review_catalog import decision_catalog

_TOKEN_KEY = token_bytes(32)
_NON_PRINCIPAL = re.compile(r'\b(?:fees?|commission|refundable|conversion|exchange)\b|手续费|换汇|可退款', re.I)


def _error(detail, field='entry_id', *, stale=False):
    return CorrectionError(detail, field, 'transfer_bridge_stale' if stale else 'invalid_transfer_bridge',
                           409 if stale else 400)


def _admit(root, month, queries):
    corrections.guard_closed(root, [month], queries=queries)
    if queries.month_reads.has_issued(root, month):
        raise _error('本月已发行，请在凭证更正中处理。', 'month', stale=True)
    if source_evidence.index_path(root, month).is_file():
        source_admission.require_stage(root, month, 'review', queries=queries)


@dataclass
class State:
    rev: str
    rows: dict
    source_inputs: dict
    owners: dict
    stable: set
    candidates: dict


def _state(root, month, *, queries, files, rev=None):
    _admit(root, month, queries)
    path = queue_path(root, month)
    if not files.exists(path):
        raise _error('本月尚无核对队列，请先识别账单。', 'month')
    doc, current = files.read_fresh(path, with_revision=True)
    if rev is not None and rev != current:
        raise review_commands.Conflict(current)
    raw = read_inputs(root, month, doc, policy_files=queries.report_files.policy_files,
                      source_reads=queries.source_reads)
    # Projection may rewrite the detached document, but the intake facts and
    # the authored document above remain untouched.
    inputs = replace(raw, document=deepcopy(raw.document))
    view = project(root, month, inputs=inputs, policy_files=queries.report_files.policy_files,
                   source_files=queries.correction_facts)
    if view['doc'].get('_source_issues') or raw.parse_error:
        raise _error('请先修复本月来源识别或关联。', 'entry_id', stale=True)
    catalog = decision_catalog(root, month=month, doc=doc, refund_files=queries.refund_files)
    journal = load_journal(root)
    registry = [r for r in accounts_registry.ensure(root, write=False)
                if not accounts_registry._deleting_now(journal, r['beancount_accounts'])]
    owners = bridge.unique_owners(registry)
    stable = {r['id'] for r in accounts_registry.load(root)}
    authored = {it['id']: it for it in doc.get('items', ())}
    groups = view['doc'].get('items', ())
    counts = Counter(it['id'] for it in groups)
    projection = {it['id']: it for it in groups}
    effective = dict(zip(queue_identity.txn_ids(view['txns']), view['txns'], strict=True))
    overrides = review_decisions.overrides(doc)
    path = root / 'ledger' / f'extracted-{month}.bean'
    pairs = matching.with_sources(raw.transactions, matching.extracted_sources(path)) if raw.transactions else ()
    rows = {}
    legacy_versions = Counter()
    for tid, (source, txn) in zip(queue_identity.txn_ids(raw.transactions), pairs, strict=True):
        item = projection.get(tid) or {}
        old = authored.get(tid) or {}
        selected = old.get('decision') or {}
        if (counts[tid] != 1 or item.get('identity_recheck') or item.get('rule_classification')
                or item.get('covered_by') or tid in view.get('reciprocal_transfers', {})
                or tid in catalog.approved_records or bridge.independent_override(overrides.get(tid))
                or review_decisions.has_decision({k: v for k, v in selected.items() if k != 'note'})
                or not source or effective.get(tid) is None):
            continue
        facts = decision_rules.item_of(txn)
        ctx = decision_rules.context(facts, txn)
        meta = txn.meta or {}
        leg = cash_leg(txn)
        owner = owners.get(facts.get('account'))
        if (not ctx['safe_counter'] or len(txn.postings) != 2
                or any(p.cost is not None or p.price is not None for p in txn.postings)
                or ctx['source_role'] != 'asset' or not owner or owner['status'] != 'active'
                or facts.get('counter_account') not in UNCATEGORIZED or ctx['direction'] not in ('in', 'out')
                or txn.date.strftime('%Y-%m') != month or txn.date > date.today()
                or set(txn.tags or ()) - {'confirmation-needed'}
                or (meta.get('n26_transaction_type') not in (None, 'transfer'))
                or (meta.get('source_account_id') and meta['source_account_id'] != owner['id'])
                or any(meta.get(k) for k in ('manual_source_link', 'manual_source_use_decision', 'merged_round',
                                             'approved_financial_fact', 'wise_funding_purchase_account', 'refundable', 'fee_amount'))
                or decision_rules._has_refund_evidence(facts, txn)
                or _NON_PRINCIPAL.search(' '.join(str(v or '') for v in (
                    txn.payee, txn.narration, meta.get('type'), meta.get('transaction_type'))))):
            continue
        try:
            decision_rules._source(ctx, 'entry_id', catalog)
            decision_rules._cash_source(ctx, catalog, 'entry_id')
        except decision_rules.DecisionError:
            continue
        opened = catalog[leg.account].get('date')
        proof = bridge.basis(txn, source)
        if (opened and opened > str(txn.date)) or bridge.basis(effective[tid], source) != proof:
            continue
        if not proof['members']:
            legacy_versions[(source, proof['version'])] += 1
        rows[tid] = (txn, dict(entry_id=tid, date=str(txn.date), source=source,
                               summary=' '.join(dict.fromkeys(filter(None, (txn.payee, meta.get('display_narration') or txn.narration)))),
                               account=leg.account, account_id=owner['id'], account_name=owner['name'],
                               amount=bridge.money(leg.units.number), currency=leg.units.currency),
                     proof)
    rows = {tid: row for tid, row in rows.items() if row[2]['members'] or
            legacy_versions[(row[2]['source'], row[2]['version'])] == 1}
    source_inputs = ((queries.month_reads.extract_trailer(path) or {}).get('inputs') or {}) if path.is_file() else {}
    if current != files.read_fresh(queue_path(root, month), with_revision=True)[1]:
        raise _error('核对队列已更新，请重新读取。', 'rev', stale=True)
    return State(current, catalog, source_inputs, owners, stable, rows)


def _targets(state, selected):
    omitted = {row[1]['account_id'] for row in selected}
    result = []
    for account, owner in state.owners.items():
        if not owner or owner['status'] != 'active' or owner['id'] not in state.stable or owner['id'] in omitted:
            continue
        facts = state.rows.get(account) or {}
        for txn, _, _ in selected:
            if facts.get('date') and facts['date'] > str(txn.date):
                break
            try:
                decision_rules.validate({**decision_rules.item_of(txn), 'decision': {'transfer_account': account}},
                                        state.rows, allow_legacy=False, txn=txn)
            except decision_rules.DecisionError:
                break
        else:
            # A multi-currency owner may have multiple real funding legs. The
            # selected target uses both stable owner ID and exact sub-account.
            name = facts.get('name') or account
            result.append(dict(account_id=owner['id'], account=account,
                               name=owner['name'] if len(owner['beancount_accounts']) == 1 else f"{owner['name']} {name}"))
    names = Counter(row['name'] for row in result)
    for row in result:
        if names[row['name']] > 1:
            row['name'] = f"{row['name']} ({row['account_id'].removeprefix('acct-')})"
    return result


def _selected(state, entry_id, other_id=None):
    start = state.candidates.get(entry_id)
    if not start:
        raise _error('请选择本月尚未决定的原币资金记录；费用、换汇及退款请单独核对。')
    if other_id is None:
        return start
    other = state.candidates.get(other_id)
    if not other:
        raise _error('请选择本月可用的另一笔资金记录。', 'other_entry_id')
    a, c = sorted((start, other), key=lambda item: cash_leg(item[0]).units.number > 0)
    debit, credit = cash_leg(a[0]), cash_leg(c[0])
    if not debit.units.number < 0 < credit.units.number or debit.units.currency != credit.units.currency:
        raise _error('请选择同币种、方向相反的两笔记录。', 'other_entry_id')
    if a[0].date > c[0].date or a[1]['account_id'] == c[1]['account_id']:
        raise _error('转出不能晚于到账，两端必须是不同账户。', 'other_entry_id')
    return a, c


def options(root, month, entry_id, *, files, queries):
    if not entry_id:
        raise _error('请选择一笔资金记录。')
    state = _state(Path(root), month, files=files, queries=queries)
    start = _selected(state, entry_id)
    choices = []
    for tid in state.candidates:
        if tid == entry_id:
            continue
        try:
            a, c = _selected(state, entry_id, tid)
        except CorrectionError:
            continue
        choices.append({**state.candidates[tid][1], 'bridge_accounts': _targets(state, (a, c))})
    return dict(rev=state.rev, entry=start[1], candidates=choices)


def _opening(root, month, target, currency):
    """Use only independent first-day assertions, not a computed book balance."""
    from datetime import timedelta
    from core import n26_binding, n26_reconciliation
    from core.contracts.source_formats import BALANCE_API_SNAPSHOT, BALANCE_BASIS_META, BALANCE_DERIVED
    start = date.fromisoformat(month + '-01')
    explicit = []
    prior = month_file(root, (start - timedelta(days=1)).strftime('%Y-%m')) if start > date.min else None
    for path in (root / 'main.bean', root / 'opening.bean', prior):
        if path is None or not path.is_file():
            continue
        entries, errors, _ = parser.parse_file(str(path))
        if not errors:
            explicit.extend(e for e in entries if isinstance(e, Balance)
                and (e.meta or {}).get(BALANCE_BASIS_META) not in (BALANCE_DERIVED, BALANCE_API_SNAPSHOT))
    if currency == 'EUR':
        current = n26_binding.get_binding(root)
        if (current and current['account_id'] == target['account_id'] and current['account'] == target['account']
                and current['start_month'] <= month and current['iban_digest']
                and saved_review.saved_queue(root, month).get('n26_statement_present')):
            statement = n26_reconciliation.read_statement(root / 'ledger' / f'extracted-{month}.bean', month)
            if (statement.account == target['account']
                    and statement.opening.meta.get('source_account_id') == target['account_id']
                    and statement.opening.meta.get('n26_iban_digest') == current['iban_digest']):
                explicit.append(statement.opening)
    values = {e.amount.number for e in explicit if e.date == start and e.account == target['account']
              and e.amount.currency == currency and e.amount.number.is_finite()}
    return next(iter(values)) if len(values) == 1 else None


def _input(body):
    keys = ('rev', 'entry_id', 'other_entry_id', 'account_id', 'account')
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k] for k in keys):
        raise _error('请选择两笔记录和一个中转账户。')
    return {k: body[k] for k in keys}


def _prepare(root, month, state, values):
    a, c = _selected(state, values['entry_id'], values['other_entry_id'])
    target = next((t for t in _targets(state, (a, c)) if all(t[k] == values[k] for k in ('account_id', 'account'))), None)
    if not target:
        raise _error('请选择两笔记录均可使用的本人中转账户。', 'account')
    currency = a[1]['currency']
    delta = bridge.net(a[0], c[0])
    opening = _opening(root, month, target, currency)
    movements = [dict(date=a[1]['date'], from_name=a[1]['account_name'], to_name=target['name'],
                      amount=bridge.money(cash_leg(a[0]).units.number.copy_negate())),
                 dict(date=c[1]['date'], from_name=target['name'], to_name=c[1]['account_name'], amount=c[1]['amount'])]
    intent = dict(version=1, input=values, bridge=target, currency=currency,
                  legs=[dict(locator=row[1]['entry_id'], original=row[1], basis=row[2],
                             source_input=state.source_inputs.get(row[2]['source'])) for row in (a, c)],
                  net_change=bridge.money(delta), opening_balance=None if opening is None else bridge.money(opening),
                  resulting_balance=None if opening is None else bridge.money(bridge.total(opening, delta)), movements=movements)
    token = mac(_TOKEN_KEY, source_evidence.digest([str(root.resolve()), month, intent]).encode(), 'sha256').hex()
    return {**intent, 'token': token}


def preview(root, month, body, *, files, queries):
    root = Path(root)
    values = _input(body)
    state = _state(root, month, files=files, queries=queries, rev=values['rev'])
    return {'rev': state.rev, **_prepare(root, month, state, values)}


@review_commands._serialized_write
def save(root, month, body, *, files, queries, publication_check, include_classified=False):
    root = Path(root)
    values = _input(body)
    token = body.get('token')
    if not isinstance(token, str) or len(token) != 64 or not token.isascii():
        raise _error('请先预览两笔转账。', 'token')
    # Read again inside the same lock used by legacy decisions. A lost HTTP
    # response can replay the exact persisted request without a second write.
    with request_memo.fresh(), request_memo.scope():
        publication_check(root)
        _admit(root, month, queries)
        _, doc = review_commands._load_doc_checked(root, month, None, files=files)
        replay = next((intent for intent in doc.get('transfer_bridges', ())
                       if intent['token'] == token and intent['input'] == values), None)
        if replay is not None:
            choices = {row['id']: row.get('decision') or {} for row in doc.get('items', ())}
            overrides = review_decisions.overrides(doc)
            if replay.get('superseded') or any(
                    not bridge.same_decision(choices.get(leg.get('locator'), {}), values['account'])
                    or bridge.independent_override(overrides.get(leg.get('locator')))
                    for leg in replay['legs']):
                raise _error('这次核对结果已有变化，请重新读取两笔记录。', 'token', stale=True)
            return {'rev': saved_review.revision_for(root, month), 'replayed': True}
        state = _state(root, month, files=files, queries=queries, rev=values['rev'])
        intent = _prepare(root, month, state, values)
        if not compare_digest(intent['token'], token):
            raise _error('原记录或中转账户已更新，请重新预览。', 'token', stale=True)
        changes = {tid: {'transfer_account': values['account']} for tid in (values['entry_id'], values['other_entry_id'])}
        return review_commands._patch_decisions_locked(root, month, values['rev'], changes, files=files, queries=queries,
                                                        include_classified=include_classified, transfer_bridge=intent)


@review_commands._serialized_write
def register_account(root, month, body, *, files, queries, publication_check, write_block):
    """Declare an owned bank account in the currency of the explicitly chosen records."""
    from re import fullmatch
    from core import account_dates
    from core.application import account_booking as booking
    from core.application.account_availability import guard_not_deleted
    from core.domain.account_retirement import DeleteError
    from core.domain.account_vocabulary import legal_tender

    root = Path(root)
    keys = ('rev', 'entry_id', 'other_entry_id', 'name', 'intent_id')
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k] for k in keys):
        raise _error('请选择两笔记录，并填写中转账户名称。', 'name')
    intent = body['intent_id']
    if not fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', intent):
        raise _error('请重新打开账户登记后重试。', 'intent_id')
    name = body['name'].strip()
    if not name or len(name) > 60 or any(ord(ch) < 32 or ch in '"\\' for ch in name):
        raise _error('请输入 1 至 60 个字的账户名称。', 'name')
    with request_memo.fresh(), request_memo.scope():
        publication_check(root)
        state = _state(root, month, files=files, queries=queries, rev=body['rev'])
        a, c = _selected(state, body['entry_id'], body['other_entry_id'])
        currency = a[1]['currency']
        if currency not in legal_tender(a[0].date):
            raise _error('请选择法币记录来登记手工银行账户。', 'currency')
        # The same intent resumes a declaration left by a failed registry write.
        # Scope the physical name to this ledger and this pair, not a display name.
        suffix = source_evidence.digest([str(root.resolve()), month, a[2], c[2], intent])[:24]
        account = 'Assets:UserBank:U' + suffix.upper()
        declared = next((row for row in booking.list_accounts(root) if row['account'] == account), None)
        try:
            guard_not_deleted(root, account)
            if declared is None:
                result = booking.ensure_template_accounts(root, [dict(
                    account=account, cn_l1='银行存款', cn_l2=name, currencies=[currency],
                    date=account_dates.TECHNICAL_OPEN, technical_open=True,
                )], queries=queries, write_block=write_block)
                if result['mode'] != 'written':
                    raise _error('此账本的科目由你手工维护，请在建账登记添加该账户。', 'name')
            elif (declared.get('cn_l2') != name or declared.get('currencies') != [currency]
                    or declared.get('cn_l1') != '银行存款' or not declared.get('technical_open')
                    or declared.get('closed_date')):
                raise _error('这次登记已对应其他账户资料，请重新查看本人账户。', 'name', stale=True)
        except (DeleteError, booking.BookingError):
            raise _error('此账户暂时无法登记，请在账户页核对后重试。', 'name') from None
    with request_memo.fresh(), request_memo.scope():
        accounts_registry.ensure(root)
    with request_memo.fresh(), request_memo.scope():
        owner = bridge.unique_owners(accounts_registry.load(root)).get(account)
        if (not owner or owner['status'] != 'active' or owner['source']['kind'] != 'manual'
                or owner['beancount_accounts'] != [account]):
            raise _error('已保留账户声明，账户登记尚待核实。请重试这次保存。', 'name', stale=True)
        return {'rev': saved_review.revision_for(root, month),
                'account': dict(account_id=owner['id'], account=account, name=owner['name'])}
