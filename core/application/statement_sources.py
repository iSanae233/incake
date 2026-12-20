"""Attach a supported statement adapter without creating an account or importing a file."""
from collections import Counter

from core import accounts_registry, n26_binding, community_statements as community
from core.account_declarations import list_accounts
from core.adapters.account_deletion_journal import load_journal
from core.adapters import community_catalog
from core.application.channel_catalogue import existing_account_channels
from core.contracts.errors import WalletError
from core.contracts.source_evidence import _id as source_id
from core.domain import statement_accounts
from core.domain.transfer_bridges import unique_owners


def _n26_eligible(row, declared):
    if not n26_binding.eligible(row):
        return False
    account = declared.get(row['beancount_accounts'][0]) or {}
    return (account.get('root') == 'Assets' and account.get('currencies') == ['EUR']
            and not account.get('closed') and not account.get('technical') and not account.get('measured_position'))


_ADAPTERS = {n26_binding.CHANNEL: (n26_binding, _n26_eligible)}


def _providers():
    return {row['id']: row for row in existing_account_channels() if row['id'] in _ADAPTERS or row.get('community_csv')}


def _upload(key, row, binding):
    if not binding or row['status'] != 'active' or row.get('deleting'):
        return None
    return f"/app/month/{binding['start_month']}?step=1&source_id={source_id(key, row['id'], 'file')}"


def capabilities(root, rows):
    providers = _providers()
    approved = community_catalog.reviewed()
    declared = statement_accounts.declarations(list_accounts(root)) if providers else {}
    owners = unique_owners(rows)
    ids = Counter(row['id'] for row in rows)
    result = {}
    linked = community.stored(root)
    n26 = n26_binding.get_binding(root)
    for row in rows:
        if ids[row['id']] != 1:
            continue
        own = linked.get(row['id'])
        unique = all(owners.get(account) is row for account in row['beancount_accounts'])
        if own and (own.get('managed_binding') or own.get('versioned')):
            current = community.public_binding(own, root=root)
            available = own['provider'] in providers and community.available(own)
            if not available or row['status'] != 'active':
                result[row['id']] = [dict(**_display(community.retained_provider(own)), currencies=own.get('currencies', [own['currency']]),
                    binding={**current, 'can_edit': False}, upload_href=None, available=False)]
                continue
        options = {}
        for key, provider in providers.items():
            if provider.get('community_csv'):
                if own and own.get('versioned') and own['provider'] == key:
                    provider = community.retained_provider(own, provider)
                if not own and key not in approved:
                    continue
                if not unique or (own and own['provider'] != key) or (n26 and n26['account_id'] == row['id']):
                    continue
                if provider.get('local_mapping'):
                    if not own:
                        continue
                    provider = {**provider, 'product': own['product'], 'format_id': own['format_id'],
                                'mapping_revision': own['mapping_revision'], 'needs': [],
                                'identity_required': own['identity_digest'] is not None,
                                'currency_required': own['currency_source'] == 'selected'}
                product = provider.get('product', 'deposit')
                if product not in options:
                    options[product] = statement_accounts.currency_options(row, declared, product)
                targets = options[product]
                if not targets or (own and (targets.get(own['currency']) != own['account']
                                             or own.get('product', 'deposit') != product)):
                    continue
                current = community.public_binding(own, root=root) if own else None
                if current and provider.get('local_mapping'):
                    current['can_edit'] = False
                result.setdefault(row['id'], []).append({
                    **_display(provider), **({'institution': approved[key]} if key in approved else {}),
                    'currencies': list(targets), 'binding': current,
                    'upload_href': _upload(key, row, current)})
                continue
            if own:
                continue
            adapter, eligible = _ADAPTERS[key]
            current = n26 if adapter is n26_binding else adapter.get_binding(root)
            attached = (current and current['account_id'] == row['id']
                        and current['account'] in row['beancount_accounts'])
            if attached or (not current and unique and eligible(row, declared)):
                binding = adapter.public_binding(current) if attached else None
                result.setdefault(row['id'], []).append({**_display(provider), 'binding': binding,
                                                         'upload_href': _upload(key, row, binding)})
    return result


def _display(provider):
    fields = ('id', 'name', 'name_en', 'source', 'ext', 'needs')
    if provider.get('community_csv'):
        fields += ('source_en', 'format_id', 'mapping_revision', 'community_csv',
                   'product', 'identity_required', 'currency_required')
    return {k: provider.get(k) for k in fields}


def account_row(root, account_id):
    # The account directory is the normal enrollment/ID-minting entry point.
    # This operation must not mint even when the supplied ID is wrong.
    saved = accounts_registry.load(root)
    if accounts_registry.by_id(saved, account_id) is None:
        raise WalletError('请从账户详情选择一个已有账户。', 'account_id', 404)
    rows = accounts_registry.ensure(root, write=False)
    row = accounts_registry.by_id(rows, account_id)
    if row is None:
        raise WalletError('请选择已有账户。', 'account_id')
    owners = unique_owners(rows)
    if (any(sum(r['id'] == row['id'] for r in records) != 1 for records in (saved, rows))
            or row['status'] == 'active' and any(owners.get(a) is not row for a in row['beancount_accounts'])):
        raise WalletError('账户科目归属不唯一，请先核对账户登记。', 'account_id', 409)
    if accounts_registry._deleting_now(load_journal(root), row['beancount_accounts']):
        row = {**row, 'deleting': True}
    return row


def attach_locked(root, account_id, body, *, queries=None):
    key = body.get('provider') if isinstance(body, dict) else None
    if isinstance(key, str) and key.startswith('csv_') and key != community_catalog.LOCAL and key not in community_catalog._bundled():
        raise WalletError('请先在账户中关联账单格式。', 'provider', 409)
    provider = _providers().get(key) if isinstance(key, str) else None
    if provider is None or provider.get('local_mapping'):
        raise WalletError('请选择已支持的账单来源。', 'provider')
    fields = provider.get('needs') or []
    allowed = {field['key'] for field in fields}
    required = {field['key'] for field in fields if not field.get('optional')}
    if provider.get('community_csv'):
        if key not in community_catalog.reviewed():
            raise WalletError('该账单来源暂不可启用，请选择其他来源。', 'provider', 409)
        allowed.update(('expected_binding', 'currency'))
    incoming = body.keys() - {'provider'}
    if not required <= incoming <= allowed:
        raise WalletError('请填写该来源所需的字段。', next(iter(sorted(required - incoming)), 'provider'))
    row = account_row(root, account_id)
    from core.application.statement_recovery import in_period, managed, issued_months
    tracked = managed(root).get(account_id)
    if tracked:
        from core.contracts.period import MONTH
        first = body.get('start_month')
        if (not isinstance(first, str) or not MONTH.fullmatch(first) or first == '9999-12'
                or not in_period(tracked, first)):
            raise WalletError('首期账单月份须在账户管理期间内。', 'start_month')
        if issued_months(root, first, queries):
            raise WalletError('该首期影响已发行报表，请选择未结期间或进入更正。', 'start_month', 409)
    declared = statement_accounts.declarations(list_accounts(root))
    if provider.get('community_csv'):
        product = provider.get('product', 'deposit')
        units = statement_accounts.currencies(row, declared, product)
        if not units:
            message = ('请选择在用的手工信用卡账户。' if product == 'credit_card'
                       else '请选择在用的手工银行存款账户。')
            raise WalletError(message, 'account_id', 409)
        if not statement_accounts.resolve(row, declared, product, body.get('currency')):
            raise WalletError('请选择账户已声明且归属唯一的结算币种。', 'currency')
        binding = community.attach(root, row, key, body['start_month'], body.get('identity'),
                                   body.get('expected_binding'), currency=body.get('currency'))
        return {'provider': {**_display(provider), 'currencies': units, 'binding': community.public_binding(binding, root=root),
                             'upload_href': _upload(key, row, binding)}}
    adapter, eligible = _ADAPTERS[key]
    if not eligible(row, declared):
        raise WalletError('请选择仍在使用的手工欧元银行账户。', 'account_id')
    binding = adapter.attach(root, row, **{field: body[field] for field in incoming})
    return {'provider': {**_display(provider), 'binding': binding, 'upload_href': _upload(key, row, binding)}}


def current_binding(root, account_id, month=None):
    row = community.stored(root, month).get(account_id)
    if not row:
        return None
    return community.public_binding(row, root=root)


def scheduled_stop(root, account_id):
    doc = community._read_bindings(root)
    if account_id in doc['accounts']:
        return None
    receipt = doc.get('receipts', {}).get(account_id, {})
    spans = doc.get('history', {}).get(account_id, [])
    return receipt.get('stop_month') or (spans[-1]['until'] if spans else None)


def _check_context(root, account_id, body, queries):
    from core.application.statement_recovery import managed, in_period, issued_months
    from core.contracts.period import MONTH

    required = {'provider', 'action', 'start_month', 'currency', 'mapping_revision', 'mapping_sha256'}
    if (not isinstance(body, dict) or not required <= body.keys() <= required | {'identity','expected_binding'}
            or body['action'] not in ('link', 'update', 'stop')):
        raise WalletError('请选择关联方式和账单格式。', 'action')
    month, key = body['start_month'], body['provider']
    if not isinstance(month, str) or not MONTH.fullmatch(month) or month == '9999-12':
        raise WalletError('请选择有效的生效月份。', 'start_month')
    if (not isinstance(key, str) or not key.startswith('csv_') or (key == community_catalog.LOCAL and body['action'] != 'stop')
            or type(body['mapping_revision']) is not int or body['mapping_revision'] < 1
            or (not isinstance(body['mapping_sha256'], str) and
                not (body['action'] == 'stop' and body['mapping_sha256'] is None))
            or not isinstance(body['currency'], str)):
        raise WalletError('请选择可用的账单格式。', 'provider')
    row = account_row(root, account_id)
    doc = community._read_bindings(root)
    prior = doc['accounts'].get(account_id)
    if key == community_catalog.LOCAL and prior and not prior.get('confirmed_rule'):
        raise WalletError('请选择已关联的账单格式。', 'provider')
    request = community.digest([account_id, body])
    if doc.get('receipts', {}).get(account_id, {}).get('request') == request:
        return row, doc, prior, request, True, []
    if row['status'] != 'active' or row.get('deleting'):
        raise WalletError('请选择在用账户。', 'account_id', 409)
    if body['action'] == 'link':
        if prior or body.get('expected_binding') is not None:
            raise WalletError('账户已有账单关联，请核对。', 'expected_binding', 409)
        last_stop = scheduled_stop(root, account_id)
        if last_stop and month < last_stop:
            raise WalletError('请选择上次停用之后的月份。', 'start_month', 409)
    else:
        if (not prior or prior['provider'] != key or prior['currency'] != body['currency']
                or body.get('expected_binding') != community._binding_revision(root, prior)):
            raise WalletError('账单关联已变化，请刷新。', 'expected_binding', 409)
        if month < prior['start_month']:
            raise WalletError('生效月份早于原关联。', 'start_month', 409)
    tracked = managed(root).get(account_id)
    if tracked and not in_period(tracked, month):
        raise WalletError('请选择账户管理期间内的月份。', 'start_month')
    return row, doc, prior, request, False, issued_months(root, month, queries)


def _definition(body, definition):
    from core.contracts.statement_csv import StatementError

    key = body['provider']
    try:
        if definition is None:
            approved = community_catalog.reviewed().get(key)
            if not approved:
                raise WalletError('请选择可用的账单格式。', 'provider', 409)
            if (approved['revision'] != body['mapping_revision']
                    or approved['mapping_sha256'] != body['mapping_sha256']):
                raise ValueError()
            definition = community_catalog.verified(key)
        info, raw = definition
        if (not isinstance(raw, bytes) or len(raw) > 16384 or
                key != 'csv_' + info['id'].replace('-', '_') or
                info['revision'] != body['mapping_revision'] or info['mapping_sha256'] != body['mapping_sha256']):
            raise ValueError()
        meta = community_catalog.describe(info, raw)
        if community.revoked(meta):
            raise WalletError('该版本已撤回，请选择其他版本。', 'mapping_revision', 409)
        return meta, raw
    except (KeyError, TypeError, ValueError, StatementError, OSError):
        raise WalletError('账单格式已变化，请重新预览。', 'mapping_revision', 409) from None


def _candidate(root, row, body, prior, definition):
    key, month = body['provider'], body['start_month']
    if body['action'] == 'stop':
        if (body['mapping_revision'] != prior['mapping_revision']
                or body['mapping_sha256'] != community.mapping_digest(prior)
                or body.get('identity') is not None):
            raise WalletError('请核对要停用的账单格式。', 'mapping_revision', 409)
        return None, None, None
    definition = _definition(body, definition)
    meta, raw = definition
    if prior and prior['identity_digest'] and not meta['identity_required']:
        raise WalletError('新版缺少本方账号，无法核实原账户。', 'identity', 409)
    if prior and meta['revision'] <= prior['mapping_revision']:
        raise WalletError('请选择较新的账单格式。', 'mapping_revision', 409)
    item, _, opened = community._prepare(root, row, key, month, body.get('identity'), None,
                                          body['currency'], definition=definition, versioned=True)
    if prior and (prior['account'] != item['account'] or prior.get('product', 'deposit') != item['product']):
        raise WalletError('账单类型或资金账户已变化。', 'account_id', 409)
    return item, opened, definition


def _change_issue(root, month, prior, item, closed):
    if closed:
        return '该月份影响已出具的报表，请通过更正处理。'
    if not community._unused(root, prior or item, since=month):
        return '生效月份或之后已有账单，请选择更晚的月份。'
    return None


def preview_change(root, account_id, body, data, *, queries, definition=None):
    from core.application import statement_recovery, managed_accounts
    from core.contracts.statement_csv import StatementError

    row, doc, prior, request, replay, closed = _check_context(root, account_id, body, queries)
    if replay:
        raise WalletError('已完成这次关联，请刷新。', 'expected_binding', 409)
    month = body['start_month']
    item, opened, definition = _candidate(root, row, body, prior, definition)
    issue = _change_issue(root, month, prior, item, closed)
    if not item:
        return dict(can_save=not issue, closed_months=closed, **({'detail': issue} if issue else {}))
    meta, raw = definition
    if not isinstance(data, bytes):
        raise WalletError('请选择 CSV 账单。', 'file')
    try:
        _, facts, summary = community._checked(month, {**item, 'opened_on':opened}, meta, raw, data, review=True)
    except StatementError as exc:
        raise WalletError(str(exc), 'file') from None
    tracked = statement_recovery.managed(root).get(account_id)
    if tracked and any(not managed_accounts.active_on(tracked, t['booking_date']) for t in facts['transactions']):
        raise WalletError('账单包含账户停用期间的记录。', 'file')
    if not community._has_evidence(facts):
        issue = community.NO_ACTIVITY
    if not issue:
        from core.application import upload_commands
        try:
            path = community._target(root, month, item['provider'], account_id)
            upload_commands._community_manifest(root, month, path, summary['file_sha256'], len(data))
        except (upload_commands.UploadError, StatementError) as exc:
            raise WalletError(str(exc), 'file', 409) from None
    observation = statement_recovery.observation(root, month, item, queries=queries)
    previous = community.previous_summary(root, month, prior) if prior else None
    return dict(account_id=account_id, account_name=row['name'], product=meta['product'],
                identity_required=meta['identity_required'], currency_required=meta['currency_required'],
                statement_summary=summary, can_save=not issue, closed_months=closed,
                recovery=statement_recovery.comparison(month, facts, observation),
                **({'previous_statement_summary': previous} if previous else {}),
                preview_rows=[{k:t[k] for k in ('row','booking_date','account_delta')} for t in facts['transactions'][:5]],
                **({'detail': issue} if issue else {}))


def _change_result(root, row, binding):
    if binding is None:
        return {'stopped': True}
    provider = community.retained_provider(binding, _providers().get(binding['provider']))
    current = community.public_binding(binding, root=root)
    return {'provider': {**_display(provider), 'currencies':[binding['currency']], 'binding':current,
                         'upload_href':_upload(binding['provider'], row, current)}}


def change_locked(root, account_id, body, *, queries):
    import secrets
    from core.adapters.json_files import atomic_json

    row, doc, prior, request, replay, closed = _check_context(root, account_id, body, queries)
    if replay:
        return _change_result(root, row, prior)
    item, _, definition = _candidate(root, row, body, prior, None)
    month = body['start_month']
    if issue := _change_issue(root, month, prior, item, closed):
        raise WalletError(issue, 'start_month', 409)
    history = doc.setdefault('history', {})
    if prior and prior['start_month'] < month:
        history.setdefault(account_id, []).append(dict(binding=prior, until=month))
    if item:
        item['binding_id'] = secrets.token_hex(16)
        for field in ('name', 'name_en'):
            label = definition[0].get(field)
            if isinstance(label, str) and label.isprintable() and len(label) <= 80:
                item['format_' + field] = label
        doc['accounts'][account_id] = item
    else:
        del doc['accounts'][account_id]
    doc['version'] = 3
    doc.setdefault('receipts', {})[account_id] = dict(
        request=request, result=community.digest(item), **({'stop_month': month} if not item else {}))
    atomic_json(community._path(root), community._seal(doc))
    return _change_result(root, row, item)
