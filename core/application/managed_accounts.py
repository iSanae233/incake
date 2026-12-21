"""Manual products with explicit management dates, independent of import providers.

The declaration, opening evidence and command receipt live together in accounts.bean.
Appending outside the generated template block lets existing close/reopen operations
preserve all three. The registry remains the sole account ID and display-name owner.
"""
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import secrets

from core import account_identity, accounts_registry
from core.adapters.account_declaration_file import ManualCounterWriter, read_declarations
from core.adapters.initialization_state import first_month, workspace_key
from core.adapters.root_lock import locked_workspace
from core.application import account_booking as booking
from core.application.initialization_draft import valid_statement_format
from core.contracts import request_memo
from core.contracts.errors import WalletError
from core.contracts.legacy_hash import correction_digest
from core.contracts.period import month_last_day
from core.domain.account_vocabulary import CREDIT_CARD, PAYABLE_CN_L1
from core.domain.transfer_bridges import unique_owners
from core.journal.core import data
from core.journal.parser import parser

PRODUCTS = ('deposit', CREDIT_CARD)
_REQUIRED = {'product', 'name', 'currency', 'start_date'}
_OPTIONAL = {'opened_on', 'opening_balance', 'statement_format', 'note'}
_AMOUNT = re.compile(r'-?(?:0|[1-9][0-9]{0,12})(?:\.[0-9]{1,2})?\Z')


def _date(value):
    try:
        return date.fromisoformat(value).isoformat() == value and value <= date.today().isoformat()
    except (ValueError, TypeError):
        return False


def _amount(value):
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise WalletError('请填写金额，最多两位小数。', 'opening_balance')
    return value


def institutions():
    from core.adapters.community_catalog import reviewed
    labels = ('institution_id', 'region', 'name', 'name_en', 'aliases', 'product',
              'export_name', 'export_name_en', 'revision', 'mapping_sha256')
    return [dict(provider=key, **{field: row[field] for field in labels})
            for key, row in reviewed().items()]


def verify_selection(selection, product):
    from core.adapters import community_catalog
    from core.contracts.statement_csv import StatementError

    if not valid_statement_format(selection):
        raise WalletError('请选择有效的账单格式。', 'statement_format')
    key = selection['provider']
    row = community_catalog.reviewed().get(key)
    try:
        if not row or row.get('product') != product:
            raise ValueError()
        meta, raw = community_catalog.verified(key)
        if (row.get('format_id') != meta['id'] or meta['product'] != product
                or meta['secondary_identity'] or meta['unverified_scope']
                or community_catalog.revoked(meta['id'], meta['revision'], meta['mapping_sha256'])
                or row['revision'] != selection['revision'] or meta['revision'] != selection['revision']
                or row['mapping_sha256'] != selection['mapping_sha256']
                or meta['mapping_sha256'] != selection['mapping_sha256']
                or sha256(raw).hexdigest() != selection['mapping_sha256']):
            raise ValueError()
    except (StatementError, KeyError, ValueError, OSError, TypeError):
        raise WalletError('账单格式已变化，请重新选择或改用手动记录。', 'statement_format', 409) from None


def validate(item, currencies, first):
    if item['product'] not in PRODUCTS:
        raise WalletError('请选择存款或信用卡账户。', 'product')
    if not isinstance(item['name'], str):
        raise WalletError('请填写账户名称。', 'name')
    try:
        name = accounts_registry._clean_name(item['name'])
    except accounts_registry.RegistryError as exc:
        raise WalletError(str(exc), 'name') from None
    if item['currency'] not in currencies:
        raise WalletError('请选择本账本支持的结算币种。', 'currency')
    start = item['start_date']
    if not _date(start) or (first and start[:7] < first):
        raise WalletError('开始记账日须在账本首月起至今天之间。', 'start_date')
    opened = item.get('opened_on')
    if opened not in (None, '') and (not _date(opened) or opened > start):
        raise WalletError('开户日不能晚于开始记账日。', 'opened_on')
    value = item.get('opening_balance')
    result = dict(product=item['product'], name=name, currency=item['currency'], start_date=start,
                  opened_on=opened or None, opening_balance=None if value in (None, '') else _amount(value))
    if item.get('statement_format') is not None:
        verify_selection(item['statement_format'], item['product'])
        result['statement_format'] = dict(item['statement_format'])
    return result


def _equity(root, policy, item):
    """Never assume an account path for a legacy chart with no opening policy."""
    if not Decimal(item['opening_balance'] or '0'):
        return None
    configured = ((policy or {}).get('opening') or {}).get('equity_account')
    start = item['start_date']
    candidates = [row['account'] for row in booking.list_accounts(root)
                  if row['root'] == 'Equity'
                  and (row['account'] == configured if configured else row['cn_l1'] == '期初权益')
                  and row['date'] <= start and (not row['closed_date'] or start < row['closed_date'])
                  and (not row['currencies'] or item['currency'] in row['currencies'])]
    if len(candidates) != 1:
        raise WalletError('无法确定本账本的期初权益科目，请核对开户日、币种与期初设置。', 'opening_balance', 409)
    return candidates[0]


def _signed(value, product):
    return -Decimal(value) if product == CREDIT_CARD else Decimal(value)


def _read_amount(opening, entry, product, currency):
    value = opening.meta.get('managed_amount')
    if isinstance(value, str) and _AMOUNT.fullmatch(value) and opening.date == entry.date:
        amount = _signed(value, product)
        if (not amount and isinstance(opening, data.Balance) and opening.account == entry.account
                and opening.amount.number == 0 and opening.amount.currency == currency):
            return value
        if amount and isinstance(opening, data.Transaction) and opening.flag == 'P' and len(opening.postings) == 2:
            own, other = opening.postings
            if (own.account == entry.account and other.account.startswith('Equity:')
                    and own.units and other.units and own.units.currency == other.units.currency == currency
                    and own.units.number == amount and other.units.number == -amount):
                return value
    raise WalletError('账户期初记录已变化，请核对。', 'opening_balance', 409)


def _entries(root):
    observed = read_declarations(root)
    if not observed or b'managed_from:' not in observed[1]:
        return []
    entries, errors, _ = parser.parse_file(BytesIO(observed[1]), report_filename=str(observed[0]))
    if errors:
        raise WalletError('账户登记文件不完整，请核对。', 'account_id', 409)
    return entries


def _index(root):
    entries = _entries(root)
    if not entries:
        return [], {}
    owners = unique_owners(account_identity.generate(root))
    closed = {e.account: e.date.isoformat() for e in entries if isinstance(e, data.Close)}
    openings = {}
    inactive = {}
    requests = {}
    for entry in entries:
        meta = entry.meta or {}
        if isinstance(entry, data.Note) and 'managed_resumed_after' in meta:
            stopped = meta['managed_resumed_after']
            if not _date(stopped) or stopped > entry.date.isoformat():
                raise WalletError('账户停用记录有误，请核对。', 'account_id', 409)
            inactive.setdefault(entry.account, []).append(
                dict(closed_date=stopped, reopened_on=entry.date.isoformat()))
        target = meta.get('managed_opening')
        if target:
            unit = meta.get('managed_currency')
            if (target, unit) in openings:
                raise WalletError('同一账户有重复的期初记录，请核对。', 'opening_balance', 409)
            openings[target, unit] = entry
        if key := meta.get('managed_request'):
            if key in requests:
                raise WalletError('账户操作记录重复，请核对。', 'request_id', 409)
            requests[key] = (meta.get('managed_intent'), target or entry.account)
    result = []
    linked = None
    for entry in entries:
        if not isinstance(entry, data.Open) or 'managed_from' not in entry.meta:
            continue
        account = entry.account
        owner = owners.get(account)
        if not owner:
            raise WalletError('账户归属已变化，请核对账户登记。', 'account_id', 409)
        product = entry.meta.get('account_product')
        units = entry.currencies or []
        multi = len(units) > 1
        if (product not in PRODUCTS or not units or len(set(units)) != len(units)
                or entry.meta.get('managed_currencies') != (','.join(units) if multi else None)
                or not re.fullmatch(r'(?:Assets|Liabilities):Managed:M[0-9a-f]{32}', account)
                or entry.meta['managed_from'] != entry.date.isoformat()
                or not account.startswith('Liabilities:' if product == CREDIT_CARD else 'Assets:')):
            raise WalletError('账户类型或币种已变化，请核对。', 'account_id', 409)
        currency = units[0]
        balances = {}
        for unit in units:
            opening = openings.pop((account, unit if multi else None), None)
            balances[unit] = _read_amount(opening, entry, product, unit) if opening is not None else None
        value = balances[currency]
        gaps = inactive.get(account, [])
        last = entry.date.isoformat()
        for gap in gaps:
            if gap['closed_date'] < last:
                raise WalletError('账户启停日期交叉，请核对。', 'account_id', 409)
            last = gap['reopened_on']
        if closed.get(account, last) < last:
            raise WalletError('停用日早于启用日，请核对。', 'account_id', 409)
        result.append(dict(account_id=owner['id'], account=account, product=product,
                           name=owner['name'], currency=currency, start_date=entry.meta['managed_from'],
                           opened_on=entry.meta.get('managed_opened_on'), closed_date=closed.get(account),
                           inactive_periods=gaps, opening_balance=value))
        if multi:
            result[-1].update(currencies=list(units), opening_balances=balances)
        if 'managed_format' in entry.meta:
            from core import community_statements, n26_binding

            if linked is None:
                linked = set(community_statements.ever_bound(root))
                native = n26_binding.get_binding(root)
                if native:
                    linked.add(native['account_id'])
            if owner['id'] not in linked:
                try:
                    selection = json.loads(entry.meta['managed_format'])
                    if not valid_statement_format(selection):
                        raise ValueError()
                except (TypeError, ValueError, RecursionError):
                    raise WalletError('待关联的账单格式记录无效。', 'statement_format', 409) from None
                result[-1]['pending_format'] = selection
    if openings:
        raise WalletError('账户期初记录的币种或归属不一致。', 'opening_balance', 409)
    return result, requests


def records(root):
    return _index(root)[0]


def active_on(row, day):
    """Transaction admission uses the existing exclusive Close boundary."""
    day = str(day)
    return (row['start_date'] <= day and (not row.get('closed_date') or day < row['closed_date'])
            and not any(gap['closed_date'] <= day < gap['reopened_on'] for gap in row.get('inactive_periods', ())))


def period_bounds(row, month):
    ""
    first, last = month + '-01', month_last_day(month).isoformat()
    start = row['start_date']
    spans = []
    for gap in row.get('inactive_periods', ()):
        spans.append((max(start, first), min(gap['closed_date'], last)))
        start = gap['reopened_on']
    spans.append((max(start, first), min(row.get('closed_date') or last, last)))
    visible = [(a, b) for a, b in spans if a <= b]
    return (visible[0][0], visible[-1][1]) if visible else None


def change_status(root, account, *, stop=None):
    """Only replace a close directive owned by this product, never a handwritten one."""
    from core.adapters.month_inventory import known_months
    from core.adapters.monthly_records import has_issued
    from core.ledger_months import impacted_closed

    if not account.startswith(('Assets:Managed:', 'Liabilities:Managed:')):
        return False
    with locked_workspace(root), request_memo.fresh():
        row = next((r for r in records(root) if r['account'] == account), None)
        if not row:
            return False
        today = date.today().isoformat()
        day = stop or today
        if not _date(day):
            raise booking.BookingError('请填写不晚于今天的有效日期。', 'date')
        if impacted_closed(root, [day[:7]], has_issued=has_issued, list_months=known_months):
            raise booking.BookingError('此操作影响已出具的报表，请先核对更正范围。', 'date')
        if stop:
            if row['closed_date'] or not active_on(row, day) or any(
                    day < gap['reopened_on'] for gap in row['inactive_periods']):
                raise booking.BookingError('请核对账户最近一次启用日。', 'date')
            _append(root, [f'{day} close {account}', '  managed_stop: TRUE'])
        else:
            closed = row['closed_date']
            if not closed or closed > today:
                raise booking.BookingError('请核对原停用日。', 'date')
            writer = ManualCounterWriter(Path(root).resolve())
            previous = f'{closed} close {account}\n  managed_stop: TRUE\n'.encode()
            if writer.previous.count(previous) != 1:
                raise booking.BookingError('原停用记录不属于账户管理，已保留原件。', 'account')
            event = (f'{today} note {account} "恢复记账"\n'
                     f'  managed_resumed_after: "{closed}"\n').encode()
            writer.replace(writer.path, writer.previous.replace(previous, event, 1))
        return True


def settings(root, *, queries):
    policy = queries.report_files.policy_files
    units = booking._settlement_units(policy.currencies(root))
    chart = read_declarations(root)
    configured = (policy.optional_projection(root) or {}).get('opening')
    rev = correction_digest([workspace_key(root), units, configured, first_month(root),
                             sha256(chart[1]).hexdigest() if chart else None,
                             account_identity.load_doc(root)])
    return dict(rev=rev, products=list(PRODUCTS), currencies=units, institutions=institutions())


def _opening(item, equity):
    value = item['opening_balance']
    if value is None:
        return []
    currency, account, start = item['currency'], item['account'], item['start_date']
    amount = _signed(value, item['product'])
    meta = [f'  managed_opening: "{account}"', f'  managed_amount: "{value}"']
    if item.get('currencies'):
        meta.append(f'  managed_currency: "{currency}"')
    if not amount:
        return [f'{start} balance {account} 0 {currency}', *meta]
    return [f'{start} P "期初余额"', *meta, f'  {account} {amount:f} {currency}',
            f'  {equity} {-amount:f} {currency}']


def _declaration(item, equity):
    product = item['product']
    group = PAYABLE_CN_L1 if product == CREDIT_CARD else '银行存款'
    start = item['start_date']
    units = ','.join(item.get('currencies') or [item['currency']])
    lines = [f"{start} open {item['account']} {units}",
             f'  cn_l1: "{group}"', '  cn_l2: ' + json.dumps(item['name'], ensure_ascii=False),
             f'  account_product: "{product}"', f'  managed_from: "{start}"']
    if item.get('currencies'):
        lines.append(f'  managed_currencies: "{units}"')
    if item['opened_on']:
        lines.append(f'  managed_opened_on: "{item["opened_on"]}"')
    if item.get('statement_format'):
        value = json.dumps(item['statement_format'], sort_keys=True, separators=(',', ':'))
        lines.append('  managed_format: ' + json.dumps(value))
    return lines, _opening(item, equity)


def _new(item):
    root = 'Liabilities' if item['product'] == CREDIT_CARD else 'Assets'
    return dict(item, account=f'{root}:Managed:M{secrets.token_hex(16)}')


def _append(root, lines):
    writer = ManualCounterWriter(Path(root).resolve())
    extra = ('\n' + '\n'.join(lines) + '\n').encode('utf-8')
    _, errors, _ = parser.parse_file(BytesIO(extra), report_filename='accounts.bean')
    if errors:
        raise WalletError('账户或期初记录格式无效，请核对。', 'account_id')
    writer.replace(writer.path, writer.previous + extra)


def _register(root, *, initial_notes=None):
    rows = account_identity.ensure(root, initial_notes=initial_notes)
    if rows != account_identity.load(root):
        raise WalletError('账户已经登记，身份回执尚未写完。请重试原请求。', 'request_id', 409)
    return rows


def install(stage, draft, pol):
    """Called only on the disposable initialization candidate, before WAL publication."""
    accounts = draft.get('managed_accounts', ())
    if not accounts:
        return {}, []
    lines, mapping, amounts = [], {}, []
    for row in accounts:
        item = validate(row, pol['currencies'], draft['start_month'])
        item = _new(item)
        physical = item['account']
        head, opening = _declaration(item, _equity(stage, pol, item))
        lines.extend([*head, *opening])
        mapping[row['draft_id']] = physical
        if item['opening_balance'] is not None:
            number = _signed(item['opening_balance'], item['product'])
            amounts.append(dict(account=physical, currency=item['currency'], amount=format(number, 'f')))
    _append(stage, lines)
    with request_memo.fresh():
        owners = unique_owners(_register(stage))
    return {key: owners[physical]['id'] for key, physical in mapping.items()}, amounts


def _opening_view(row, body):
    if 'opening_balances' not in row:
        return row
    unit = body['currency']
    return dict(row, currency=unit, opening_balance=row['opening_balances'][unit])


def _submit(root, body, opening, queries, *, statement_units=None):
    from core.application.corrections import guard_closed
    from core.composition.publication import guard
    from core import initialization

    required = {'account_id', 'currency', 'opening_balance'} if opening else _REQUIRED
    required = required | {'request_id', 'rev'}
    if not isinstance(body, dict) or not required <= body.keys() <= (required if opening else required | _OPTIONAL):
        raise WalletError('请核对账户资料。', 'account_id')
    try:
        note = account_identity.clean_note(body.get('note', ''))
    except account_identity.RegistryError as exc:
        raise WalletError(str(exc), exc.field) from None
    rid = body['request_id']
    if not isinstance(rid, str) or not rid.strip() or len(rid) > 200:
        raise WalletError('请核对本次请求标识。', 'request_id')
    key = correction_digest(['managed', rid])
    intent = correction_digest({k:v for k,v in body.items() if k != 'rev'})
    with locked_workspace(root), request_memo.fresh():
        guard.require(root, write=True)
        if not first_month(root) and (not initialization._has_content(root) or initialization._continuation(root)):
            raise WalletError('请先确认建账草稿。', 'account_id', 409)
        existing, requests = _index(root)
        if key in requests:
            previous, physical = requests[key]
            if previous != intent:
                raise WalletError('同一次账户操作的内容已变化。', 'request_id', 409)
            _register(root, initial_notes={physical: note} if note else None)
            row = next(row for row in existing if row['account'] == physical)
            return _opening_view(row, body) if opening else row
        current = settings(root, queries=queries)
        if body['rev'] != current['rev']:
            raise WalletError('账户登记已有变化，请刷新后核对。', 'rev', 409)
        policy = queries.report_files.policy_files.optional_projection(root)
        if opening:
            item = next((r for r in existing if r['account_id'] == body['account_id']), None)
            if not item or body['currency'] not in item.get('currencies', [item['currency']]):
                raise WalletError('请选择当前账本的账户和币种。', 'account_id', 409)
            item = _opening_view(item, body)
            if item['opening_balance'] is not None:
                raise WalletError('已提供期初余额，请核对原凭证。', 'opening_balance', 409)
            item['opening_balance'] = _amount(body['opening_balance'])
            lines = _opening(item, _equity(root, policy, item))
            suffix = lines[3:]
            lines = lines[:3]
        else:
            item = _new(validate(body, current['currencies'], first_month(root)))
            if statement_units and len(statement_units) > 1:
                if (statement_units[0] != item['currency'] or len(set(statement_units)) != len(statement_units)
                        or not set(statement_units) <= set(current['currencies'])):
                    raise WalletError('账本不支持结单中的全部结算币种。', 'currency')
                item['currencies'] = list(statement_units)
            if any(r['account'] == item['account'] for r in booking.list_accounts(root)):
                raise WalletError('账户登记已变化，请重新核对。', 'account_id', 409)
            lines, suffix = _declaration(item, _equity(root, policy, item))
        guard_closed(root, [item['start_date'][:7]], queries=queries)
        lines.extend([f'  managed_request: "{key}"', f'  managed_intent: "{intent}"', *suffix])
        _append(root, lines)
        queries.invalidate(root)
        with request_memo.fresh():
            _register(root, initial_notes={item['account']: note} if note else None)
            row = next(row for row in records(root) if row['account'] == item['account'])
            return _opening_view(row, body) if opening else row


def create(root, body, *, queries):
    return _submit(root, body, False, queries)


def set_opening(root, body, *, queries):
    return _submit(root, body, True, queries)
