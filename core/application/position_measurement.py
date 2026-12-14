"""Review and recover an existing custom custody position without accepting price inputs."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from core.journal.core.data import Open, Transaction
from core.journal.parser import printer

from core.contracts.errors import ViewError
from core.contracts.legacy_hash import correction_digest
from core.contracts.period import month_last_day
from core.domain import accounting_policy, market_prices
from core.hierarchy import fvadj_sibling, is_fvadj


FETCH = 'position_observe'
ADOPT = 'position_measurement'
FIELDS = {'kind', 'account', 'symbol', 'currency', 'revision'}
STALE = '持仓或行情依据已有变化，请重新读取本月待办。'
_MISSING = {
    'security_symbol': '证券代码', 'listing_market': '上市市场', 'quote_currency': '报价币',
    'unsupported_symbol': '证券代码不符合当前提供商支持的格式',
    'unsupported_market': '目前只支持纳斯达克和纽约证券交易所',
    'unsupported_quote_currency': '目前只支持美元报价',
    'market_qualified_commodity': '该证券须使用独立的带市场账簿商品码（例如 AAPL.XNAS）',
    'conflicting_listing': '同一账簿商品码有多个证券登记',
}


def _position(entries, account, symbol, end, currencies):
    ""
    total = {}
    history = []
    valid = True
    for entry in entries:
        if not isinstance(entry, Transaction):
            continue
        for leg in entry.postings:
            units = leg.units
            if not units or not units.number:
                continue
            if leg.account != account:
                continue
            if entry.date > end:
                continue
            total[units.currency] = total.get(units.currency, Decimal(0)) + units.number
            valid &= units.currency == symbol and leg.cost is not None and leg.cost.currency in currencies
        if entry.date <= end and any(leg.account == account for leg in entry.postings):
            history.append(entry)
    return total.get(symbol, Decimal(0)), any(total.values()), valid, history


def _listing_state(root, entries, document, day, account, symbol, binding=None):
    qty, held, valid, history = _position(entries, account, symbol, day, accounting_policy.currencies(document))
    if not held:
        return None, None, (), history
    if not valid or qty <= 0:
        return None, None, ('position_lots',), history
    listing, missing = market_prices.pricing_listing(entries, symbol, day)
    if not listing:
        return None, None, missing, history
    if binding is not None and (listing.key != binding.meta[market_prices.LISTING_META]
                                or binding.meta.get('measurement_currency') != listing.currency
                                or accounting_policy.unit_cost(document, entries, through=day).get(account)
                                != (listing.currency, binding.account)):
        return listing, None, ('registration_conflict',), history
    if listing.currency not in accounting_policy.currencies(document):
        return listing, None, ('reporting_currency',), history
    observed, conflict = market_prices.listing_observation(entries, listing, day, Path(root).resolve() / 'prices.bean')
    if conflict:
        return listing, None, ('quote_conflict',), history
    if (binding is not None and day.strftime('%Y-%m') == accounting_policy.measurement_start(binding).strftime('%Y-%m')
            and (not observed or observed.revision != binding.meta.get('measurement_observation'))):
        return listing, None, ('adopted_observation_changed',), history
    return listing, observed, (), history


def _message(missing):
    key = missing[0]
    if key == 'position_lots':
        return '此入口需要单一账簿商品的正持仓及已入账的批次成本。请核对持仓数量、商品码与成本币。'
    if key == 'registration_conflict':
        return '当前上市身份、报价币或计量去向与已登记的依据不同，请核对原登记，不能改用另一市场的报价。'
    if key == 'reporting_currency':
        return '报价币尚未纳入本账簿的列报币种。请先核对会计配置。'
    if key == 'quote_conflict':
        return '当月有同商品码但币种、市场来源或收盘价冲突的记录。请核对原行情；不会采用或覆盖这些价格。'
    if key == 'adopted_observation_changed':
        return '已采用的收盘观察不再与原依据一致。请恢复原观察或核对计量登记；不会自动改用其他价格。'
    return '当前没有可采用的行情或匹配的结单。请核对证券登记。' + '、'.join(_MISSING[k] for k in missing) + '。'


def _adoption_revision(root, month, account, first, history, observed):
    from core.adapters.legacy_read_identity import root_key

    return correction_digest((root_key(root), month, account, first, observed,
                              [printer.format_entry(entry) for entry in history]))


def review_receipt_matches(root, month, entries, document, binding, body):
    if binding.meta['measurement_symbol'] != body['symbol']:
        return False
    account = body['account']
    _, observed, missing, history = _listing_state(root, entries, document, month_last_day(month), account,
                                                    body['symbol'], binding)
    return bool(not missing and observed and body['revision'] == _adoption_revision(
        root, month, account, binding.meta['measurement_from'], history, observed))


def registered_gaps(root, entries, document, day):
    """Final worker gate. Never fall back to the generic ticker price fetch for these positions."""
    if day.strftime('%Y-%m') < accounting_policy.setting(document, 'fair_value.first_month', '2026-07'):
        return
    for (account, symbol), binding in market_prices.listing_registrations(entries, through=day).items():
        listing, observed, missing, _ = _listing_state(root, entries, document, day, account, symbol, binding)
        if missing:
            yield symbol, _message(missing)
        elif listing and not observed:
            yield symbol, f'尚无 {day} 所需的有效收盘观察。请在本月第三步从 {market_prices.LISTING_PROVIDER} 获取。'


def reviews(root, month, entries, *, queries, unregistered, declared, document, chart_rows, later_issued,
            eligible_adjustment):
    from core.account_identity import generate
    from core.adapters.legacy_read_identity import root_key

    end = month_last_day(month)
    registered = market_prices.listing_registrations(entries, through=end)
    targets = (*unregistered, *registered)
    if not targets:
        return []
    owners = {account: owner for owner in generate(root) if owner['status'] == 'active'
              for account in owner['beancount_accounts']}
    result = []
    for account, symbol in dict.fromkeys(targets):
        binding = registered.get((account, symbol))
        listing, observed, missing, history = _listing_state(root, entries, document, end, account, symbol, binding)
        if not missing and (not listing or binding and observed):
            continue
        owner = owners.get(account, {})
        row = dict(account=account, symbol=symbol, label=owner.get('name') or declared.get(account, {}).get('cn_l2') or account,
                   href='/app/books/account-balances?' + urlencode({'month': month, 'account': account}),
                   action='核对原持仓账户')
        status = row['recovery'] = dict(registered=binding is not None, state='no_available_source', missing=list(missing))
        if listing:
            status['listing'] = dict(symbol=listing.ticker, venue=listing.venue, currency=listing.currency,
                                     provider=market_prices.LISTING_PROVIDER)
        elif identity := market_prices.declared_listing(entries, symbol, end):
            status['identity'] = identity
        adj = fvadj_sibling(account)
        row['detail'] = _message(missing) if missing else None
        opens = [e for e in chart_rows if isinstance(e, Open) and e.account == account]
        if later_issued:
            status.update(state='correction_required', missing=[])
            row.update(href='/app/statements?' + urlencode({'month': later_issued, 'closing': 1}),
                       action='查看受影响的正式报表', detail=f'{later_issued} 已出具正式报表，计量依据需通过更正核对。')
        elif not binding and (owner.get('source', {}).get('kind') != 'manual' or len(opens) != 1
                              or opens[0].currencies != [symbol] or not account.startswith('Assets:')
                              or account.startswith('Assets:Intangible') or is_fvadj(account)
                              or not eligible_adjustment(account)
                              or declared.get(adj, {}).get('date', '') > end.isoformat()
                              or any(isinstance(e, Transaction) and any(p.account == adj for p in e.postings) for e in entries)):
            status['missing'] = ['custody_or_adjustment']
            row['detail'] = '此入口需要已登记的独立手工托管持仓科目、单一商品币种和未使用的计量调整去向。请核对原科目。'
        elif missing:
            if missing[0] in ('conflicting_listing', 'registration_conflict', 'quote_conflict',
                              'adopted_observation_changed'):
                status['state'] = 'conflict'
        elif month < accounting_policy.setting(document, 'fair_value.first_month', '2026-07'):
            status.update(missing=['measurement_period'])
            row['detail'] = '本月早于账本配置的公允价值首次计量期间。请核对生效期间。'
        elif observed:
            first = max(end.replace(day=1), min(entry.date for entry in history), opens[0].date)
            revision = _adoption_revision(root, month, account, first, history, observed)
            row.update(date=first, observation=observed, confirmation=dict(kind=ADOPT, account=account, symbol=symbol,
                                                     currency=listing.currency, revision=revision),
                       detail='可采用这笔已核验的同月收盘观察，登记持仓的计量依据。用途与流动性仍需另行核对。')
            status.update(state='observation_available', observation=dict(date=observed.day.isoformat(), value=str(observed.value)))
        elif end >= date.today():
            status.update(state='awaiting_close', missing=['observation'])
            row['detail'] = '本月尚未结束；月末后才能获取正式收盘观察。'
        elif str(Path(root).resolve() / 'prices.bean') not in queries.load(root).options.get('include', ()):
            status.update(missing=['prices_file'])
            row['detail'] = '账本未加载专用行情文件 prices.bean。请先核对账本引用，不能将普通金额当作行情。'
        else:
            revision = correction_digest((root_key(root), month, account, listing, owner.get('id'),
                                          bool(binding), [printer.format_entry(entry) for entry in history]))
            status.update(state='provider_available', missing=['observation'],
                          fetch=dict(kind=FETCH, account=account, symbol=symbol, currency=listing.currency, revision=revision))
            prefix = '持仓已登记计量；' if binding else '持仓已入账；'
            row['detail'] = prefix + '本月尚无符合该证券、市场及币种的收盘观察。'
        result.append(row)
    return result


def fetch_review_observation(root, month, body, *, queries, guard, read_positions):
    """Fetch outside the write lock; revalidate the same month and position before appending."""
    from core.adapters import market_quotes, price_file
    from core.application.price_updates import publish_listing_close_locked
    from core.contracts import request_memo
    from core.contracts.source_errors import SourceError

    if set(body) != FIELDS or any(not isinstance(body[key], str) for key in body):
        raise ViewError('请使用本月待办提供的行情获取操作。', 'account', 400)
    day = month_last_day(month)

    def inspect():
        if queries.month_reads.has_issued(root, month):
            raise ViewError('该月已发行，请先预览更正。', 'month', 409)
        entries = queries.load(root).entries
        row = next((r for r in read_positions(root, month, entries, queries=queries)
                    if (r.get('recovery') or {}).get('fetch') == body), None)
        if row is None:
            raise ViewError(STALE, 'account', 409)
        return market_prices.pricing_listing(entries, body['symbol'], day)[0]

    with guard.write_scope(root):
        listing = inspect()
    try:
        close = market_quotes.fetch_listing_close(listing, day)
    except SourceError as exc:
        raise ViewError(f'{market_prices.LISTING_PROVIDER} 未提供可采用的收盘观察：{exc.phase}。请核对上市身份，或稍后重新读取。',
                        'account', 502) from None
    with guard.write_scope(root), request_memo.fresh():
        if inspect() != listing or close.listing != listing:
            raise ViewError(STALE, 'account', 409)
        publish_listing_close_locked(Path(root).resolve(), day, close, files=price_file)
        queries.invalidate(root)
    return {'month': month, 'saved': True}
