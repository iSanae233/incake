"""Month-specific statement choices and read-only recovery facts for managed accounts."""
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
import re

from core.adapters.json_files import atomic_json, read_json
from core.adapters.upload_files import file_snapshot, upload_receipts
from core.contracts.errors import WalletError
from core.contracts.period import MONTH
from core.contracts.source_evidence import digest, _id
from core.contracts.statement_csv import StatementError


def managed(root):
    from core.application.managed_accounts import records
    rows = records(root)
    by_id = {row['account_id']: row for row in rows}
    if len(by_id) != len(rows):
        raise WalletError('账户标识重复，请核对账户。', 'account_id', 409)
    return by_id


def in_period(row, month):
    from core.application.managed_accounts import period_bounds
    return period_bounds(row, month) is not None


def _path(root, month):
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == '9999-12':
        raise WalletError('请选择有效月份。', 'month')
    path = Path(root).resolve() / 'config' / 'statement-methods' / (month + '.json')
    if path.resolve() != path or path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise WalletError('无法验证本月核对方式。', 'month', 409)
    return path


def _choices(root, month):
    try:
        value = read_json(_path(root, month), {'version': 1, 'month': month, 'choices': {}})
        if (not isinstance(value, dict) or value.get('version') != 1 or value.get('month') != month
                or not isinstance(value.get('choices'), dict)):
            raise ValueError()
        for entry in value['choices'].values():
            if (not isinstance(entry, dict) or entry.get('mode') not in ('manual', 'automatic')
                    or any(not re.fullmatch('[0-9a-f]{64}', entry[k]) for k in ('basis', 'previous'))):
                raise ValueError()
        return value
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise WalletError('无法核实本月核对方式，请恢复原文件。', 'month', 409) from None


def issued_months(root, month, queries=None):
    from core.ledger_months import impacted_closed
    if queries is None:
        from core.adapters.month_inventory import known_months
        from core.adapters.monthly_records import has_issued
    else:
        known_months = queries.month_reads.known_months
        has_issued = queries.month_reads.has_issued
    return impacted_closed(root, [month], has_issued=has_issued, list_months=known_months)


def _adopted_files(root, month):
    # Old full-month extractions can predate the per-source index. Require
    # their original even if a later explicit removal also removed its receipt.
    from core.adapters.source_catalogue_files import legacy_recognition
    from core.source_evidence import read_index

    index = read_index(root, month)
    if index is not None:
        return set(index['sources']), set()
    legacy = legacy_recognition(root, month)
    return set(), {name for _, name in legacy[3]} if legacy else set()


def _evidence(root, month, row, binding, adopted_files):
    """A missing or invalid previous original never counts as an empty month."""
    from core import community_statements as csv, n26_binding
    from core.application import channel_catalogue
    provider = binding['provider']
    available = False
    summary = original = issue = None
    native = provider == n26_binding.CHANNEL
    if native:
        channel = channel_catalogue.by_id(provider)
        available = bool(channel)
        if not channel:
            return False, None, None, '账单来源暂不可用。', True
        folder = Path(root).resolve() / 'imports' / month
        path = folder / channel_catalogue.target_name(channel, month)
    else:
        try:
            csv._format(binding)
            available = True
        except StatementError:
            issue = '此格式暂不可用，已核实的原件仍保留。'
    try:
        if not native:
            path = csv._target(root, month, provider, row['account_id'])
        if path.is_symlink() or path.resolve() != path:
            raise StatementError(csv.STALE)
        if path.exists():
            original = dict(name=path.name, **file_snapshot(path)[0])
            if not native:
                _, _, summary = csv.read_statement(root, month, provider, row['account_id'], path)
        else:
            receipts = upload_receipts(path.parent)
            adopted, legacy = adopted_files()
            if (receipts is None or path.name in receipts or path.name in legacy
                    or _id(provider, row['account_id'], 'file') in adopted):
                raise StatementError('原件缺失，请恢复后核对。')
    except (StatementError, OSError):
        return available, original, None, '无法核实已收原件，请恢复原件后核对。', True
    return available, original, summary, issue, False


def _method_basis(month, row, binding):
    return digest([month, row['account_id'], row['account'], row['currency'], row['product'],
                   row['start_date'], binding])


def _projection(root, month, *, queries=None):
    from core import community_statements as csv, n26_binding
    path = _path(root, month)
    rows = [row for row in managed(root).values() if in_period(row, month)]
    if not rows:
        return []
    choices = _choices(root, month)['choices']
    bindings = csv.stored(root, month)
    native = n26_binding.get_binding(root)
    if native and native['start_month'] > month:
        native = None
    conflict = native and native['account_id'] in bindings
    if native:
        bindings[native['account_id']] = dict(native, provider=n26_binding.CHANNEL, currency='EUR', product='deposit')
    suspended = bool(issued_months(root, month, queries))
    ledger = path.parents[2]
    stat = ledger.stat()

    @cache
    def adopted_files():
        return _adopted_files(root, month)

    projected = []
    for row in rows:
        owner, currency = row['account_id'], row['currency']
        binding = bindings.get(owner)
        enabled = bool(binding and binding['start_month'] <= month)
        key = owner + ':' + currency
        basis = _method_basis(month, row, binding if enabled else None)
        saved = choices.get(key)
        mode = 'automatic' if enabled else 'manual'
        available = False
        blocking = False
        original = summary = issue = None
        if enabled:
            if (row.get('currencies') != binding.get('currencies')
                    or (conflict and native['account_id'] == owner)
                    or (binding['account'], binding['currency'], binding.get('product', 'deposit'))
                    != (row['account'], currency, row['product'])):
                issue = '账单与当前账户或币种不一致，请核对关联。'
                blocking = True
            else:
                available, original, summary, issue, blocking = _evidence(root, month, row, binding, adopted_files)
            if saved and saved['basis'] == basis:
                mode = saved['mode']
        can_upload = bool(available and mode == 'automatic' and not suspended and not blocking)
        can_switch = bool(enabled and binding['provider'] != n26_binding.CHANNEL and not suspended and
                          not blocking and (available or mode == 'automatic'))
        data = dict(account_id=owner, account=row['account'], name=row['name'], currency=currency,
                    product=row['product'], provider=binding['provider'] if enabled else None,
                    start_month=binding['start_month'] if binding else None,
                    mode=mode, available=available, can_upload=can_upload, can_switch_mode=can_switch,
                    statement_summary=summary, issue=issue, original=original, blocking=blocking)
        if row.get('currencies'):
            data['currencies'] = row['currencies']
        data['revision'] = digest([str(ledger), stat.st_dev, stat.st_ino, basis, data, saved])
        projected.append((data, basis, key, saved))
    return projected


def month_sources(root, month, *, queries=None):
    return [row for row, *_ in _projection(root, month, queries=queries)]


def manual_only(root, month, *, rows=None):
    if rows is None:
        rows = month_sources(root, month)
    return bool(rows) and all(row['mode'] == 'manual' and not row['original'] and not row['blocking'] for row in rows)


def set_method_locked(root, month, body, *, queries):
    """Called in the book's write scope. Never mutate bindings, originals or adopted entries."""
    from core.application.corrections import guard_closed
    if (not isinstance(body, dict) or set(body) != {'account_id','currency','mode','revision'}
            or body['mode'] not in ('manual','automatic') or not isinstance(body['revision'], str)):
        raise WalletError('请选择账户、币种和核对方式。', 'mode')
    guard_closed(root, [month], queries=queries)
    for row, basis, key, saved in _projection(root, month, queries=queries):
        if (row['account_id'], row['currency']) != (body['account_id'], body['currency']):
            continue
        if body['revision'] != row['revision']:
            if saved and saved['basis'] == basis and saved['previous'] == body['revision'] and saved['mode'] == body['mode']:
                return row
            raise WalletError('账户或原件已变化，请刷新后核对。', 'revision', 409)
        if body['mode'] == row['mode']:
            return row
        if not row['can_switch_mode']:
            raise WalletError('此来源不支持切换本月核对方式。', 'mode', 409)
        if row['blocking']:
            raise WalletError(row['issue'], 'mode', 409)
        if body['mode'] == 'automatic' and not row['available']:
            raise WalletError('请先在账户中启用可用的账单来源。', 'mode', 409)
        value = _choices(root, month)
        value['choices'][key] = dict(mode=body['mode'], previous=row['revision'], basis=basis)
        path = _path(root, month)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(path, value)
        return next(item for item in month_sources(root, month, queries=queries)
                    if item['account_id'] == row['account_id'] and item['currency'] == row['currency'])
    raise WalletError('本月没有对应的账户和币种。', 'account_id', 409)


def observation(root, month, binding, *, queries=None):
    """Only the selected settlement leg can participate in this comparison."""
    from core.adapters import month_block_read, manual_link_records
    from core.domain.manual_source_facts import active_links, _cash
    from core.contracts.legacy_hash import correction_digest, transaction_content

    files = queries.entry_files if queries is not None else month_block_read
    links = queries.correction_facts.manual_links if queries is not None else manual_link_records._load
    account, unit = binding['account'], binding['currency']
    owner = binding['account_id']
    start = date.fromisoformat(month + '-01')
    end = start.replace(day=monthrange(start.year, start.month)[1])
    manuals = []
    for entry_id, item in files.manual_index(root).items():
        txn = item['txn']
        if not -3 <= (txn.date-start).days <= (end-start).days+3:
            continue
        cash = _cash(txn)
        for currency in binding.get('currencies', [unit]):
            amount = cash.get((account, currency))
            if amount is not None:
                manuals.append(dict(entry_id=entry_id, date=str(txn.date), account_delta=format(amount, 'f'),
                                    **({'currency': currency} if binding.get('currencies') else {}),
                                    revision=correction_digest(transaction_content(txn))))
    confirmed = []
    for link in active_links(links(root)):
        facts = link.get('source_facts') or {}
        meta = facts.get('meta') or {}
        if (link.get('decision') == 'same_transaction' and (link.get('imported') or {}).get('month') == month
                and meta.get('source_account_id') == owner and meta.get('source_provider') == binding['provider']
                and meta.get('source_format_id') == binding['format_id']):
            for leg in facts.get('cash') or ():
                if leg['account'] == account and leg['currency'] in binding.get('currencies', [unit]):
                    confirmed.append(dict(entry_id=link['manual']['entry_id'], date=facts['date'],
                        **({'currency': leg['currency']} if binding.get('currencies') else {}),
                        account_delta=leg['amount'], row=meta.get('source_row'), description=facts['narration'],
                        native_id=meta.get('source_native_id'), revision=link.get('revision')))
    state = _choices(root, month)['choices'].get(owner + ':' + unit)
    if state:
        from core.community_statements import _stored_record
        record = managed(root).get(owner)
        if not record or state['basis'] != _method_basis(month, record, _stored_record(binding)):
            state = None
    return dict(manual=sorted(manuals, key=lambda r: r['entry_id']), confirmed=confirmed, method=state)


def comparison(month, facts, snapshot):
    """Never equate coincident amounts. A saved link must still prove this exact source row."""
    possible = defaultdict(list)
    remaining = {}
    for row in snapshot['manual']:
        possible[row.get('currency'), Decimal(row['account_delta'])].append(row)
        if row['date'][:7] == month:
            remaining[row['entry_id'], row.get('currency')] = row
    confirmed = defaultdict(list)
    for record in snapshot['confirmed']:
        key = (record.get('currency'), record['date'], Decimal(record['account_delta']), record['row'],
               record['description'], record['native_id'])
        confirmed[key].append(record['entry_id'])
        remaining[record['entry_id'], record.get('currency')] = record
    counts = Counter(matched=0, new=0, ambiguous=0, missing=0)
    rows = []
    for row in facts['transactions']:
        on, amount = row['booking_date'], Decimal(row['account_delta'])
        earlier = confirmed[row.get('currency'), on, amount, str(row['row']), row['description'], row['native_id']]
        ids = [m['entry_id'] for m in possible[row.get('currency'), amount]
               if abs((date.fromisoformat(m['date'])-date.fromisoformat(on)).days) <= 3]
        ids.extend(earlier)
        status = 'matched' if len(earlier) == len(ids) == 1 else 'ambiguous' if ids else 'new'
        for entry_id in ids:
            remaining.pop((entry_id, row.get('currency')), None)
        counts[status] += 1
        rows.append(dict(row=row['row'], booking_date=on, account_delta=row['account_delta'],
                         **({'currency': row['currency']} if 'currency' in row else {}),
                         status=status, manual_ids=ids))
    missing = [{k: m[k] for k in ('entry_id', 'date', 'account_delta', 'currency') if k in m} for m in remaining.values()]
    counts['missing'] = len(missing)
    return dict(counts=dict(counts), rows=rows, missing=missing)
