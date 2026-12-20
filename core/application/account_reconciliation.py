"""Reconcile each managed balance independently, without creating a balancing entry."""
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from pathlib import Path
import re

from core.adapters.json_files import atomic_json, read_json, stamp
from core.adapters.manual_csv_receipts import pending_targets
from core.adapters.root_lock import locked_workspace
from core.application import managed_accounts, statement_recovery
from core.contracts import request_memo
from core.contracts.errors import WalletError
from core.contracts.legacy_hash import transaction_content
from core.contracts.month_files import reconciliation_path
from core.contracts.period import MONTH, month_last_day
from core.contracts.source_evidence import digest, _id
from core.domain.account_vocabulary import CREDIT_CARD
from core.journal.core.data import Transaction
from core.ledger_months import impacted_closed


_AMOUNT = re.compile(r'-?(?:0|[1-9][0-9]{0,12})(?:\.[0-9]{1,2})?')
_ACTIVITIES = ('no_activity', 'complete', 'incomplete')
_MESSAGES = {
    'opening_missing': ('account_opening_missing', '请先补录期初余额。'),
    'missing': ('account_balance_missing', '请核对本期实际余额和流水。'),
    'difference': ('account_balance_difference', '实际余额与账面不符，请核对流水。'),
    'incomplete': ('account_activity_incomplete', '本期流水尚未核对完整。'),
    'stale': ('account_review_changed', '本期记录有变化，请重新核对。'),
}


def _text(value):
    if value is None:
        return None
    return format(value.normalize(), 'f') if value else '0'


def _path(root, month):
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == '9999-12':
        raise WalletError('请选择有效月份。', 'month')
    p = reconciliation_path(Path(root).resolve(), month)
    if p.is_symlink() or p.resolve() != p or p.exists() and (not p.is_file() or p.stat().st_nlink != 1):
        raise WalletError('核对记录路径异常，请检查账本。', 'month', 409)
    return p


def _scope_key(account, currency):
    # The managed declaration has an independent ID even in two books that
    # reused the same draft/request ID. It survives archive and candidate copies.
    return digest([account, currency])


def _load(path, month):
    try:
        doc = read_json(path, dict(version=1, month=month, accounts={}))
        if (not isinstance(doc, dict) or type(doc.get('version')) is not int or doc['version'] != 1
                or doc.get('month') != month or not isinstance(doc.get('accounts'), dict)):
            raise ValueError()
        for key, row in doc['accounts'].items():
            if (not isinstance(row, dict) or not re.fullmatch(r'acct-[0-9]{4,}:[A-Z]{3}', key)
                    or row['activity'] not in _ACTIVITIES or not _AMOUNT.fullmatch(row['actual_balance'])
                    or any(not re.fullmatch('[a-f0-9]{64}', row[k]) for k in ('basis', 'request', 'subject'))
                    or row['proof'] != digest([month, key, {k:v for k,v in row.items() if k != 'proof'}])):
                raise ValueError()
        return doc
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        raise WalletError('无法核实本月的核对记录，请先恢复原记录。', 'month', 409) from None


def _ledger_amounts(entries, rows, month):
    """Use posted, currency-specific units. Never treat an opening transaction as activity."""
    by_account = {(r['account'], r['currency']): r for r in rows}
    opening = defaultdict(Decimal)
    movements = defaultdict(list)
    for txn in entries:
        if not isinstance(txn, Transaction) or txn.date.isoformat()[:7] > month:
            continue
        changes = defaultdict(Decimal)
        for posting in txn.postings:
            key = posting.account, getattr(posting.units, 'currency', None)
            if key in by_account:
                changes[key] += posting.units.number
        for key, amount in changes.items():
            record = by_account[key]
            if record['product'] == CREDIT_CARD:
                amount = -amount
            if txn.date.isoformat() < month + '-01' or (txn.meta or {}).get('managed_opening') == key[0]:
                opening[key] += amount
            else:
                movements[key].append((digest(transaction_content(txn)), txn.date.isoformat(), amount))
    return opening, movements


def _adopted(root, month, source, *, index, legacy):
    """Match the original to the published recognition, for both extraction paths."""
    from core.source_input_snapshot import COMMUNITY_PREFIX
    from core import community_statements
    from core.adapters.upload_files import file_snapshot
    if not source['original'] or source.get('blocking'):
        return False
    provider, owner = source['provider'], source['account_id']
    name = source['original']['name']
    key = _id(provider, owner, 'file')
    summary = source['statement_summary']
    if index is not None:
        result = index['sources'].get(key) or {}
        groups = result.get('groups') or []
        if (len(groups) != 1 or groups[0].get('name') != name
                or (summary and groups[0].get('statement_summary') != summary)):
            return False
        inputs = result.get('inputs') or {}
    elif legacy:
        _, _, inputs, sections = legacy
        if not any(filename == name for _, filename in sections):
            return False
    else:
        return False
    if summary:
        revision = community_statements.input_revision(root, month, provider, owner)
        return bool(revision and inputs.get(COMMUNITY_PREFIX + key) == revision
                    and inputs.get(name) == summary['file_sha256'])
    return inputs.get(name) == file_snapshot(Path(root) / 'imports' / month / name)[1]


def _bank_facts(root, month, source, currency, movements, entries, *, queries):
    """Match the full set of posted movements, including duplicates and compensating pairs."""
    from core import community_statements, n26_binding, n26_reconciliation
    from core.contracts.errors import CloseError
    provider = source['provider']
    if provider == n26_binding.CHANNEL:
        try:
            statement = n26_reconciliation.read_statement(Path(root) / 'ledger' / f'extracted-{month}.bean', month)
            view = n26_reconciliation.statement_view(root, month, statement, entries, queries=queries)
        except CloseError as exc:
            return None, False, str(exc)
        return Decimal(view['bank_closing']), n26_reconciliation.ready(view), n26_reconciliation.issue_reason(view)
    summary = source['statement_summary']
    # A currency total describes activity, never a closing balance. A later
    # single-currency statement can only certify the corresponding balance.
    if summary.get('currency') != currency:
        return None, False, None
    closing = Decimal(summary['closing']) if summary.get('closing') is not None else None
    if closing is None or not summary['complete']:
        return (-closing if closing is not None and source['product'] == CREDIT_CARD else closing), False, None
    path = Path(root) / 'imports' / month / source['original']['name']
    _, facts, _ = community_statements.read_statement(root, month, provider, source['account_id'], path)
    sign = -1 if source['product'] == CREDIT_CARD else 1
    expected = Counter((r['booking_date'], sign * Decimal(r['account_delta'])) for r in facts['transactions'])
    actual = Counter((day, amount) for _, day, amount in movements)
    return sign * closing, expected == actual, None if expected == actual else '账单与已入账流水不一致，请逐笔核对。'


def _evaluate(record, month, source, opening, movements, previous, *, adopted, bank, scope, frozen):
    key = record['account'], record['currency']
    start, end = managed_accounts.period_bounds(record, month)
    known = record['opening_balance'] is not None
    initial = opening[key] if known else None
    txns = movements[key]
    balance = initial + sum(amount for _, _, amount in txns) if known else None
    summary = source['statement_summary']
    observed, verified_rows, bank_issue = bank
    if end != month_last_day(month).isoformat():
        observed = None
    sign = -1 if record['product'] == CREDIT_CARD else 1
    basis = digest([month, record['account_id'], key, record['product'], start, end, _text(initial),
                    sorted(token for token, _, _ in txns), source['mode'], source['provider'], summary, adopted])
    confirmed = previous and previous['basis'] == basis
    actual = Decimal(previous['actual_balance']) if previous else None
    activity = previous['activity'] if previous else None
    verified = bool(known and adopted and verified_rows and observed is not None)
    if verified and not previous:
        actual = observed
        activity = 'complete' if txns else 'no_activity'
    issue = bank_issue
    if source.get('blocking'):
        issue = source['issue']
    elif source['original'] and not adopted:
        issue = '请先核实并采用已上传的账单。'
    elif source['mode'] == 'automatic' and not adopted:
        issue = '请先采用账单，或选择本月手动核对。'
    elif (summary and known and summary.get('currency') == record['currency']
          and summary.get('opening') is not None and sign * Decimal(summary['opening']) != initial):
        issue = '账单期初余额与账面不符，请先核对。'
    if not known:
        state = 'opening_missing'
    elif issue:
        state = 'incomplete'
    elif previous and not confirmed:
        state = 'stale'
    elif actual is None:
        state = 'missing'
    elif actual != balance or (observed is not None and observed != balance):
        state = 'difference'
        if observed is not None and observed != balance:
            issue = '账单期末余额与账面不符，请核对流水。'
    elif activity == 'incomplete':
        state = 'incomplete'
    elif verified:
        state = 'verified'
    else:
        state = 'confirmed'
    done = state in ('verified', 'confirmed')
    can_confirm = known and not frozen and not issue and state != 'verified'
    activities = ['complete' if txns else 'no_activity', 'incomplete'] if can_confirm else []
    data = dict(account_id=record['account_id'], name=record['name'], currency=record['currency'],
                product=record['product'], start=start, end=end, opening_balance=_text(initial),
                transaction_count=len(txns), book_balance=_text(balance), actual_balance=_text(actual),
                difference=_text(actual - balance) if actual is not None and known else None,
                activity=activity, status=state, required=True, mode=source['mode'],
                statement_balance=_text(observed), statement_summary=summary,
                can_confirm=can_confirm, allowed_activities=activities,
                rev=digest([scope, basis, previous, source['issue']]))
    if not done:
        code, message = _MESSAGES[state]
        data['issue'] = dict(code=code, detail=issue or message, account_id=data['account_id'], currency=data['currency'])
    return data, basis


def _balances(records):
    """One monthly source per owner, one independent obligation per declared unit."""
    for record in records:
        if 'currencies' not in record:
            yield record
            continue
        for currency in record['currencies']:
            yield dict(record, currency=currency, opening_balance=record['opening_balances'][currency])


def _view(root, month, doc, queries):
    records = [r for r in managed_accounts.records(root) if statement_recovery.in_period(r, month)]
    response = dict(month=month, accounts=[], manual_only=False, complete=True, blockers=[])
    pending = pending_targets(root, month, queries=queries)
    if pending:
        first = min(pending.values())
        issue = dict(code='manual_csv_pending', month=first,
                     detail=f'{first} 批量补记尚未全部保存，请重新选择原文件并核实剩余记录。')
        response.update(manual_csv_pending=issue, complete=False)
        response['blockers'].append(issue)
    if not records:
        return response, {}
    if queries.observes_apply_status(root):
        issue = dict(code='apply_recovery_required', detail='请先恢复上次入账。')
        return {**response, 'complete': False, 'blockers': [issue]}, {}
    sources = statement_recovery.month_sources(root, month, queries=queries)
    by_id = {source['account_id']: source for source in sources}
    for record in records:
        source = by_id.get(record['account_id'])
        if (not source or len(by_id) != len(sources) or source['account'] != record['account']
                or source['currency'] != record['currency'] or source.get('currencies') != record.get('currencies')):
            raise WalletError('无法核实本月账户归属，请检查账户。', 'account_id', 409)
    rows = list(_balances(records))
    frozen = bool(impacted_closed(root, [month], has_issued=queries.month_reads.has_issued,
                                 list_months=queries.month_reads.known_months))
    st = Path(root).stat()
    scope = [queries.scopes.physical_identity(root), st.st_dev, st.st_ino]
    index = legacy = None
    if any(s['original'] for s in sources):
        index = queries.source_reads.read_index(root, month)
        if index is None:
            legacy = queries.source_reads.legacy_recognition(root, month)
    bases = {}
    adopted_by_id = {owner: _adopted(root, month, source, index=index, legacy=legacy)
                     for owner, source in by_id.items()}
    with localcontext() as ctx:
        ctx.prec = 48
        entries = queries.load(root).entries
        opening, movements = _ledger_amounts(entries, rows, month)
        for row in rows:
            key = row['account_id'] + ':' + row['currency']
            source = by_id[row['account_id']]
            if key in bases:
                raise WalletError('无法核实本月账户归属，请检查账户。', 'account_id', 409)
            adopted = adopted_by_id[row['account_id']]
            txns = movements[row['account'], row['currency']]
            bank = (_bank_facts(root, month, source, row['currency'], txns, entries, queries=queries)
                    if adopted else (None, False, None))
            saved = doc['accounts'].get(key)
            if saved and saved['subject'] != _scope_key(row['account'], row['currency']):
                raise WalletError('核对记录不属于当前账户，请恢复本账本的记录。', 'account_id', 409)
            result, bases[key] = _evaluate(row, month, source, opening, movements, saved,
                                           adopted=adopted, bank=bank, scope=scope, frozen=frozen)
            response['accounts'].append(result)
            if (row['account'], row['currency']) in pending:
                result.update(status='incomplete', can_confirm=False, allowed_activities=[], issue=dict(
                    response['manual_csv_pending'], account_id=row['account_id'], currency=row['currency']))
                continue
            if 'issue' in result:
                response['blockers'].append(result['issue'])
    response['complete'] = not response['blockers']
    response['manual_only'] = statement_recovery.manual_only(root, month, rows=sources)
    return response, bases


def status(root, month, *, queries):
    """Keep the eligibility result independent of current workflow/read-model state."""
    return _view(root, month, _load(_path(root, month), month), queries)[0]


def confirm(root, month, body, *, queries):
    from core.application.corrections import guard_closed
    if (not isinstance(body, dict) or set(body) != {'account_id','currency','activity','actual_balance','rev'}
            or not all(isinstance(value, str) for value in body.values())):
        raise WalletError('请核对账户、币种、余额和流水状态。', 'account_id')
    if not _AMOUNT.fullmatch(body['actual_balance']):
        raise WalletError('请输入实际余额，最多两位小数。', 'actual_balance')
    if body['activity'] not in _ACTIVITIES:
        raise WalletError('请选择本期流水状态。', 'activity')
    with locked_workspace(root), request_memo.fresh():
        guard_closed(root, [month], queries=queries)
        path = _path(root, month)
        doc = _load(path, month)
        view, bases = _view(root, month, doc, queries)
        row = next((r for r in view['accounts'] if r['account_id'] == body['account_id']
                    and r['currency'] == body['currency']), None)
        if not row:
            raise WalletError('本月账户或币种已变化，请重新核对。', 'account_id', 409)
        key = row['account_id'] + ':' + row['currency']
        if row.get('issue', {}).get('code') == 'manual_csv_pending':
            raise WalletError(row['issue']['detail'], 'account_id', 409)
        prior = doc['accounts'].get(key)
        if prior and prior['request'] == digest(body) and prior['basis'] == bases[key]:
            return view
        if body['rev'] != row['rev'] or not row['can_confirm']:
            raise WalletError('账户记录已经变化或暂不能核对，请刷新。', 'rev', 409)
        if body['activity'] not in row['allowed_activities']:
            raise WalletError('请核对交易笔数，零笔时请选择无交易。', 'activity')
        record, = (r for r in managed_accounts.records(root) if r['account_id'] == row['account_id'])
        saved = dict(basis=bases[key], subject=_scope_key(record['account'], row['currency']),
                     request=digest(body), actual_balance=body['actual_balance'],
                     activity=body['activity'], confirmed_at=stamp())
        saved['proof'] = digest([month, key, saved])
        doc['accounts'][key] = saved
        atomic_json(path, doc)
        return status(root, month, queries=queries)
