"""Register first positions only from a selected broker's verified statement."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from core.journal.core.data import Balance, Close, Open, Price, Transaction
from core.journal.parser import parser, printer

from core.application import account_booking, account_availability
from core.contracts.account_declaration_rows import MEASUREMENT_FIELDS
from core.contracts.booking_markers import MARK_ACCOUNTS_OUT
from core.contracts.errors import CloseError
from core.contracts.period import month_last_day
from core.domain import accounting_policy, market_prices
from core.domain.cashflow import CASH_CN_L1
from core.hierarchy import fvadj_sibling
from core.contracts.legacy_hash import correction_digest
from core.source_membership import members


BROKER_CHANNELS = frozenset(('ibkr', 'za_invest'))


def _positive(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _trades(txn, tools):
    ""
    cash = tuple((p.account, p.units, p.price) for p in txn.postings if p.account in tools
                 and getattr(p.units, 'currency', None) and p.cost is None
                 and isinstance(p.units.number, Decimal) and p.units.number.is_finite() and p.units.number < 0)
    if len(cash) != 1:
        return ()
    cash_account = cash[0][0]
    parent, _, _ = cash_account.rpartition(':')
    if str(txn.date) < tools[cash_account]['date']:
        return ()
    securities = []
    for posting in txn.postings:
        units = posting.units
        cost = posting.cost
        symbol = getattr(units, 'currency', None)
        if (symbol and ':' not in symbol and posting.account == f'{parent}:{symbol}'
                and posting.account not in tools and _positive(units.number) and cost is not None
                and (_positive(getattr(cost, 'number_per', None)) or _positive(getattr(cost, 'number_total', None))
                     or _positive(getattr(cost, 'number', None)))
                and isinstance(cost.currency, str) and cost.currency != symbol):
            securities.append((posting.account, symbol, txn.date, units.number, cost, cash))
    return tuple(securities) if len(securities) == 1 else ()


def _broker_tools(root, declared):
    from core.account_identity import generate

    return {row['id']: (row['source']['channel'], row['name'], {
                account: declared[account] for account in row['beancount_accounts']
                if account.startswith('Assets:') and account in declared and not declared[account]['closed']
                and declared[account]['cn_l1'] in CASH_CN_L1
            }) for row in generate(root) if (row['status'] == 'active' and row['source']['kind'] == 'channel'
                                            and row['source']['channel'] in BROKER_CHANNELS)}


def _eligible_records(index, sources, needed, end):
    """Consider only v2 members and independent same-statement quantity evidence."""
    holdings = {}
    for bundle in index['sources'].values():
        descriptor = bundle['descriptor']
        selected = sources.get(descriptor.get('account_id'))
        if selected is None or descriptor['channel_id'] != selected[0] or not selected[2]:
            continue
        channel, label, tools = selected
        for group in bundle['groups']:
            ids = group['identity_records']
            if group['channel'] != channel or not any(member in needed for member in ids):
                continue
            entries = []
            for member, text in zip(ids, group['entries'], strict=True):
                rows, errors, _ = parser.parse_string(text)
                if not errors and len(rows) == 1:
                    entries.append((member, rows[0]))
            asserted, quoted = _statement_observations([entry for member, entry in entries if member is None], end)
            for member, entry in entries:
                if member in needed and isinstance(entry, Transaction):
                    records = [trade for trade in _trades(entry, tools) if trade[:2] in asserted]
                    if records:
                        holdings[member] = (records, tools, label, quoted)
    return holdings


def _statement_observations(entries, end):
    asserted = {(entry.account, entry.amount.currency) for entry in entries
                if isinstance(entry, Balance) and end <= entry.date <= end + timedelta(days=1)
                and entry.amount.number.is_finite() and entry.amount.number >= 0}
    prices = market_prices.price_map(entries)
    quoted = {(symbol, ccy) for (symbol, ccy), series in prices.items()
              if (day := max((on for on, _ in series if end - timedelta(days=4) <= on <= end), default=None))
              and len(values := {value for on, value in series if on == day}) == 1 and _positive(next(iter(values)))}
    return asserted, quoted


def _amount(cost):
    return getattr(cost, "number", getattr(cost, "number_per", None))


def _posted_trade(txn, base, tools):
    account, symbol, day, quantity, cost, _ = base
    if txn.date != day or not any(p.account == account and p.units and p.units.currency == symbol
                                   and p.units.number == quantity and p.cost
                                   and (p.cost.currency, _amount(p.cost)) == (cost.currency, _amount(cost))
                                   for p in txn.postings):
        return False
    if (txn.meta or {}).get("investment_contribution") == "noncash_reward":
        from core.domain.investment_facts import external_reward_amount
        try:
            return external_reward_amount(txn) is not None
        except ValueError:
            return False
    match = _trades(txn, tools)
    return len(match) == 1 and match[0][:4] == base[:4] and match[0][5] == base[5]


def _registration(root, month, policy_files):
    from core.account_declarations import list_accounts
    declared = {row['account']: row for row in list_accounts(root)}
    document = accounting_policy.effective(month, *policy_files.pair(root, missing_projection=True))
    chart = Path(root) / 'accounts.bean'
    chart_rows = parser.parse_file(str(chart))[0] if chart.is_file() else []
    measurement = accounting_policy.unit_cost(document, chart_rows, through=month_last_day(month))
    measured_brokers = {base.rpartition(':')[0] for base, (_, adj) in measurement.items()
                        if adj == fvadj_sibling(base)}
    snapshots = accounting_policy.snapshot(document)
    return declared, document, measurement, measured_brokers, snapshots, chart_rows


def _eligible_adjustment(account, declared, snapshots, chart_rows, document):
    adj = fvadj_sibling(account)
    if (any(account == target or account.startswith(target + ':') for target in snapshots)
            or declared.get(account, {}).get('cn_l1', '交易性金融资产') != '交易性金融资产'):
        return False
    if adj not in declared:
        return True
    row = declared[adj]
    opens = [entry for entry in chart_rows if isinstance(entry, Open) and entry.account == adj]
    return (len(opens) == 1 and not row['closed'] and row['currencies'] == [accounting_policy.functional_currency(document)]
            and row['cn_l1'] == '交易性金融资产'
            and not opens[0].meta.keys() & set(MEASUREMENT_FIELDS))


def register_first_positions(root, month, transactions, source_index, *, writer, policy_files):
    """Register a verified security lot and a compatible adjustment in the apply transaction."""
    if not source_index or source_index['version'] != 2:
        return []
    transactions = [txn for txn in transactions if members(txn) and any(p.cost is not None for p in txn.postings)]
    path = Path(root) / 'accounts.bean'
    if not transactions or not path.is_file():
        return []
    declared, document, measurement, measured_brokers, snapshots, chart_rows = _registration(root, month, policy_files)
    def new_adjustment(account):
        return (account not in measurement and fvadj_sibling(account) not in declared
                and _eligible_adjustment(account, declared, snapshots, chart_rows, document))

    pending = [txn for txn in transactions if any(p.cost is not None and (p.account not in declared
                 or new_adjustment(p.account) or (p.account in measurement and measurement[p.account][1] not in declared))
                 for p in txn.postings)]
    if not pending:
        return []
    tools = _broker_tools(root, declared)
    if not tools:
        return []
    needed = {member for txn in pending for member in members(txn)}
    proved = _eligible_records(source_index, tools, needed, month_last_day(month))
    proposed = {}
    for txn in pending:
        if txn.date.strftime('%Y-%m') != month:
            continue
        for member in members(txn):
            original, settlement, label, quotes = proved.get(member, ((), {}, '', set()))
            trades = _trades(txn, settlement)
            if not trades and (txn.meta or {}).get('investment_contribution') == 'noncash_reward':
                # Reward adoption preserves the exact original cost lot; only its offset changes.
                trades = [trade for trade in original if _posted_trade(txn, trade, settlement)]
            for trade in trades:
                if trade not in original:
                    continue
                account, symbol, day = trade[:3]
                parent = account.rpartition(':')[0]
                quote = trade[4].currency
                if quote not in accounting_policy.currencies(document) or (
                        parent not in measured_brokers and (symbol, quote) not in quotes):
                    quote = None
                previous = proposed.get(account)
                if previous is None or day < previous[1]:
                    proposed[account] = (symbol, day, declared.get(parent, {}).get('cn_l2') or label, quote)
                elif quote and not previous[3]:
                    proposed[account] = (*previous[:3], quote)
                elif quote and previous[3] != quote:
                    raise CloseError(f'{symbol} 的计量报价币不一致，请核对券商结单。')
    additions = {}
    metadata = {}
    for account, (symbol, day, label, quote) in sorted(proposed.items()):
        if account not in declared:
            additions[account] = (symbol, day, label)
        configured = measurement.get(account)
        if configured is None and quote and new_adjustment(account):
            configured = (quote, fvadj_sibling(account))
            metadata[configured[1]] = _measurement_meta(account, quote, day)
        if configured and configured[1] not in declared:
            adj = configured[1]
            if adj != fvadj_sibling(account):
                raise CloseError(f'证券计量去向 {adj} 尚未登记，请核对现行会计策略。')
            additions[adj] = (accounting_policy.functional_currency(document), day, symbol + ' 公允价值调整')
    return _publish(path, root, additions, metadata, writer=writer) if additions or metadata else []


def _measurement_meta(account, quote, day):
    return dict(measured_position=account, measurement_currency=quote, measurement_from=day)


def _publish(path, root, additions, metadata, *, writer):
    if writer is None or path.is_symlink():
        raise CloseError('当前账户登记文件不能在入账期间安全更新。')
    contents = path.read_bytes()
    rows, errors, _ = parser.parse_string(contents.decode('utf-8'))
    if errors:
        raise CloseError('账户登记文件无法读取，请先核对账户登记。')
    closed = {entry.account for entry in rows if isinstance(entry, Close)}
    retired = closed | set(account_availability.retired_accounts(root))
    opened = {entry.account: entry for entry in rows if isinstance(entry, Open)}
    for account in additions:
        if account in retired or account in opened or any(other.startswith(account + ':') for other in opened):
            raise CloseError(f'证券明细 {account} 已停用、删除或用途冲突，请核对账户登记。')
    directives = []
    for account, (currency, day, label) in additions.items():
        declaration = account_booking.validate_account(dict(account=account, date=day.isoformat(), currencies=[currency],
                                                            cn_l1='交易性金融资产', cn_l2=label))
        meta = {**{key: declaration[key] for key in ('cn_l1', 'cn_l2')}, **metadata.get(account, {})}
        directives.append(printer.format_entry(Open(meta, day, account, [currency], None)).rstrip())
    newline = b'\r\n' if b'\r\n' in contents else b'\n'
    original = contents.splitlines(keepends=True)
    existing = metadata.keys() - additions.keys()
    if any(account in retired or account not in opened or
           metadata[account].keys() & opened[account].meta.keys() for account in existing):
        raise CloseError('证券计量科目已有变化，请重新读取。')
    existing = sorted(existing, key=lambda key: opened[key].meta['lineno'], reverse=True)
    for account in existing:
        entry = opened[account]
        line = entry.meta['lineno']
        rendered = printer.format_entry(entry._replace(meta=metadata[account])).splitlines()[1:]
        original[line:line] = [part.encode('utf-8') + newline for part in rendered]
    if directives:
        block = newline.join('\n\n'.join(directives).encode('utf-8').splitlines()) + newline * 2
        index = next((at for at, line in enumerate(original) if line.rstrip() == MARK_ACCOUNTS_OUT.encode('ascii')), None)
        if index is not None:
            original[index:index] = [block]
        else:
            original.extend((b'' if original and original[-1].endswith(newline) else newline, newline, block))
    updated = b''.join(original)
    if parser.parse_string(updated.decode('utf-8'))[1]:
        raise CloseError('证券计量登记无法通过科目文件校验。')
    writer.replace(path, updated)
    return sorted(set(additions) | set(metadata))


def _legacy_groups(root, month, sources, rows, *, source_reads):
    """Use unchanged original bytes and same-file observations for legacy ZA imports."""
    from core.adapters.extract_sections import extracted_sources, read_extract_trailer
    from core.application.month_inputs import extract_digest
    from core.contracts.source_formats import with_sources

    path = Path(root) / 'ledger' / f'extracted-{month}.bean'
    if not path.is_file():
        return []
    receipt = read_extract_trailer(path) or {}
    if not receipt.get('extract') or receipt['extract'] != extract_digest(path, read_sections=extracted_sources):
        return []
    entries, errors, _ = parser.parse_file(str(path))
    if errors:
        return []
    groups = {}
    for name, entry in with_sources(entries, extracted_sources(path)):
        groups.setdefault(name, []).append(entry)
    result = []
    for row in rows:
        selected = sources.get(row['account_id'])
        if row['status'] != 'current' or row['channel_id'] != 'za_invest' or not selected or selected[0] != 'za_invest':
            continue
        _, label, tools = selected
        for name in row['files']:
            original = (receipt.get('inputs') or {}).get(name)
            if original and source_reads.investment_receipt(root, month, name, original) == original:
                result.append((groups.get(name, ()), tools, label))
    return result


def _current_groups(root, month, sources, rows, *, source_reads):
    index = source_reads.read_index(root, month)
    if not index or index['version'] != 2:
        return _legacy_groups(root, month, sources, rows, source_reads=source_reads)
    if index.get('aggregate') != source_reads.aggregate_digest(root, month):
        return []
    accepted = {row['id'] for row in rows if row['status'] == 'current'
                and (row['last_attempt'] or {}).get('outcome') != 'failed'}
    result = []
    for identity, bundle in index['sources'].items():
        source = bundle['descriptor']
        selected = sources.get(source['account_id'])
        if identity not in accepted or not selected or source['channel_id'] != selected[0]:
            continue
        channel, label, tools = selected
        for group in bundle['groups']:
            if group['channel'] != channel:
                continue
            parsed = [parser.parse_string(text) for text in group['entries']]
            if all(not errors and len(entries) == 1 for entries, errors, _ in parsed):
                result.append(([entries[0] for entries, _, _ in parsed], tools, label))
    return result


def _position_evidence(groups, end):
    proofs, closing = [], {}
    for group, tools, _ in groups:
        balances, quotes = _statement_observations(group, end)
        proofs.extend((trade, tools) for entry in group if isinstance(entry, Transaction)
                      for trade in _trades(entry, tools) if trade[:2] in balances
                      and (trade[1], trade[4].currency) in quotes)
        roots = {account.rpartition(':')[0] for account in tools}
        for entry in group:
            if not isinstance(entry, Balance) or not end <= entry.date <= end + timedelta(days=1):
                continue
            account, symbol = entry.account, entry.amount.currency
            parent, _, leaf = account.rpartition(':')
            if parent in roots and leaf == symbol and _positive(entry.amount.number):
                closing.setdefault((account, symbol), set()).update(
                    (ccy, entry.amount.number) for code, ccy in quotes if code == symbol)
    return proofs, closing


def position_reviews(root, month, entries, *, queries):
    """Read-only current-month repair targets with independently identified quotations."""
    from urllib.parse import urlencode

    from core import source_status
    from core.application import position_measurement

    document = queries.report_files.policy_files.optional_projection(root) or {}
    end = month_last_day(month)
    valuation_entries = queries.report_files.valuation_entries(root, month, entries, document)
    uncovered = market_prices.unmapped_positions(valuation_entries, document, end)
    if not uncovered and not market_prices.listing_registrations(valuation_entries, through=end):
        return []
    if queries.month_reads.has_issued(root, month):
        return [dict(account=account, symbol=symbol) for account, symbol in uncovered]
    declared, current_policy, _, _, snapshots, chart_rows = _registration(root, month, queries.report_files.policy_files)
    sources = _broker_tools(root, declared) if uncovered else {}
    by_parent = {tool.rpartition(':')[0]: (identity, label)
                 for identity, (_, label, tools) in sources.items() for tool in tools}
    rows = source_status.read_snapshot(root, month, queries=queries).rows if sources else ()
    groups = _current_groups(root, month, sources, rows, source_reads=queries.source_reads) if sources else ()
    proofs, closing = _position_evidence(groups, end)
    acquired, held = {}, {}
    used_adjustments = set()
    for entry in entries:
        if not isinstance(entry, Transaction) or entry.date > end:
            continue
        for p in entry.postings:
            if p.cost is not None and p.units and p.units.number:
                key = (p.account, p.units.currency)
                acquired[key] = min(acquired.get(key, entry.date), entry.date)
                held[key] = held.get(key, Decimal(0)) + p.units.number
            if 'fv-auto' not in (entry.tags or ()):
                used_adjustments.add(p.account)
    later_issued = next((period for period in queries.month_reads.known_months(root) if period >= month
                         and queries.month_reads.has_issued(root, period)), None)
    result, custom = [], []
    for account, symbol in uncovered:
        owner, label = by_parent.get(account.rpartition(':')[0], (None, None))
        if not owner:
            custom.append((account, symbol))
            continue
        matching = [row for row in rows if row['account_id'] == owner]
        params = urlencode({'step': 1, 'source_id': matching[0]['id']}) if len(matching) == 1 else None
        row = dict(account=account, symbol=symbol, label=label or declared.get(account, {}).get('cn_l2') or account,
                   href=(f'/app/month/{month}?{params}' if params else
                         '/app/books/account-balances?' + urlencode({'month': month, 'account': account})),
                   action='核对券商结单' if params else '核对原持仓账户')
        key = (account, symbol)
        first = acquired.get(key)
        inception = end.replace(day=1)
        quotes = {quote for quote, quantity in closing.get(key, ()) if quantity == held.get(key)}
        if first and first >= inception:
            quotes &= {trade[4].currency for trade, tools in proofs
                      if trade[:2] == key and trade[2] == first
                      and sum(_posted_trade(entry, trade, tools) for entry in entries if isinstance(entry, Transaction)) == 1}
        quotes &= set(accounting_policy.currencies(document))
        if (len(quotes) == 1 and first and not later_issued and fvadj_sibling(account) not in used_adjustments
                and _eligible_adjustment(account, declared, snapshots, chart_rows, document)):
            quote = next(iter(quotes))
            effective = max(first, inception)
            row['confirmation'] = dict(kind='position_measurement', account=account, symbol=symbol, currency=quote,
                                       revision=correction_digest((month, account, symbol, quote, effective.isoformat(),
                                                                   str(held[key]), queries.source_reads.aggregate_digest(root, month))))
            row['date'] = effective
        elif later_issued:
            row['href'] = '/app/statements?' + urlencode({'month': later_issued, 'closing': 1})
            row['action'] = '查看受影响的正式报表'
            row['detail'] = f'{later_issued} 已出具正式报表，计量依据需通过更正核对。'
        elif params:
            row['recovery'] = {'state': 'source_reextract', 'registered': False, 'source_id': matching[0]['id'],
                               'missing': ['same_source_closing_evidence']}
        result.append(row)
    return result + position_measurement.reviews(
        root, month, valuation_entries, queries=queries, unregistered=custom, declared=declared, document=current_policy,
        chart_rows=chart_rows, later_issued=later_issued,
        eligible_adjustment=lambda account: _eligible_adjustment(account, declared, snapshots, chart_rows, document))


def confirm_position_measurement(root, month, body, *, queries):
    """The caller holds the normal publication lock; revalidate the current evidence."""
    from core.adapters.account_declaration_file import ManualCounterWriter
    from core.application import position_measurement
    from core.contracts.errors import ViewError

    if (set(body) != position_measurement.FIELDS
            or any(not isinstance(body[key], str) for key in body)):
        raise ViewError('请重新读取本月的持仓与计量依据。', 'account', 400)
    if queries.month_reads.has_issued(root, month):
        raise ViewError('该月已发行，请先预览更正。', 'month', 409)
    entries = queries.load(root).entries
    account, currency = body['account'], body['currency']
    for entry in entries:
        if (isinstance(entry, Open) and entry.account == fvadj_sibling(account)
                and (entry.meta or {}).get('measured_position') == account
                and entry.meta.get('measurement_currency') == currency
                and isinstance(effective := entry.meta.get('measurement_from'), date)
                and effective.strftime('%Y-%m') == month):
            if entry.meta.get(market_prices.LISTING_META):
                document = queries.report_files.policy_files.optional_projection(root) or {}
                if position_measurement.review_receipt_matches(root, month, entries, document, entry, body):
                    return {'month': month, 'saved': True}
            elif entry.meta.get('measurement_receipt') == body['revision']:
                return {'month': month, 'saved': True}
    target = next((row for row in position_reviews(root, month, entries, queries=queries)
                   if row.get('confirmation') == body), None)
    if target is None:
        raise ViewError('持仓或结单依据已有变化，请重新读取本月待办。', 'account', 409)
    adj = fvadj_sibling(account)
    first = target['date']
    path = Path(root) / 'accounts.bean'
    additions = {} if any(isinstance(entry, Open) and entry.account == adj for entry in entries) else {
        adj: (accounting_policy.base_of(queries.report_files.policy_files.currencies(root)), first, target['symbol'] + ' 公允价值调整')}
    metadata = {adj: {**_measurement_meta(account, currency, first), 'measurement_receipt': body['revision']}}
    if (observed := target.get('observation')) is not None:
        metadata[adj].update({market_prices.LISTING_META: observed.listing.key,
                              'measurement_symbol': observed.listing.commodity,
                              'measurement_observation': observed.revision})
    try:
        _publish(path, root, additions, metadata, writer=ManualCounterWriter(root))
    except (CloseError, ValueError) as exc:
        raise ViewError(str(exc), 'account', 409) from None
    queries.invalidate(root)
    return {'month': month, 'saved': True}
