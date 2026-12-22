from datetime import date
from hashlib import sha256
import hmac
from pathlib import Path
import re
import secrets

from core import account_identity, community_statements as statements, n26_binding, workspaces
from core.account_declarations import list_accounts
from core.adapters import community_catalog as catalog, csv_trials, format_store
from core.adapters.legacy_read_identity import root_key
from core.application import managed_accounts, statement_sources as sources
from core.contracts.errors import WalletError
from core.contracts.period import MONTH
from core.contracts.source_evidence import digest
from core.contracts.statement_csv import StatementError
from core.domain.statement_accounts import currency_options, declarations
from core.domain.transfer_bridges import unique_owners


_KEY = secrets.token_bytes(32)
_SELECTION = {'format_id', 'revision', 'mapping_sha256'}
_LIMIT = 4 * 1024 * 1024
# Keep the original rule available for replay of existing links. New Wise
# accounts use the native channel, which also handles multi-currency statements.
_NATIVE_WISE = 'wise-timestamp'
# The two Canadian TD exports share the same five columns and date/sign rules.
# Keep both IDs valid for existing accounts but offer one choice for a new account.
_TD_ALIAS = 'trial-firefly-5a9e3861287f'
_TD_SHARED = 'trial-bank2ynab-38c259ab1fea'
_STALE = '账户或账单格式已变化，请重新预览。'


def trial_directory():
    try:
        catalog = csv_trials.directory()
    except ValueError:
        raise WalletError('账单格式目录缺失或损坏。', status=409) from None
    entries = {item['format_id']: item for item in catalog['formats']}
    for entry in entries.values():
        allowed = entry['format_id'] != _NATIVE_WISE and csv_trials.importable(entry)
        entry.update(rule_sha256=csv_trials.rule_digest(entry), can_import=allowed)
    if _TD_ALIAS in entries and entries.get(_TD_SHARED, {}).get('can_import'):
        entries[_TD_ALIAS]['alias_of'] = _TD_SHARED
    return dict(catalog, ready=csv_trials.available())


def _read_export(form, data, *, inspect=False, registration=False):
    if inspect and form.get('format_id') == _NATIVE_WISE:
        raise WalletError('请在添加账户中选择 Wise，使用原生账单导入。', 'format_id')
    conflicts = []
    try:
        result = csv_trials.read(form, data, inspect=inspect, conflicts=conflicts, registration=registration)
        if form.get('format_id') == _TD_SHARED:
            conflicts = [c for c in conflicts if c['format_id'] != _TD_ALIAS or c['fields']]
        return result, {'format_conflicts': conflicts} if conflicts else {}
    except ValueError as exc:
        code, _, position = str(exc).partition(' ')
        message = {
            'catalog': '请检查应用安装。',
            'preview_only': '此格式仅供预览。',
            'mapping_size': '表头过长，无法保存格式。',
            'stale': '格式目录已更新，请重选。',
            'options': '请核对预览选项。',
            'evidence': '请先核对指定的列。',
            'service_unavailable': '受限解析服务不可用，请检查应用安装。',
            'currency': '请核对三位大写币种代码。',
            'currency_column': '消费原币不能作为账户结算币种，请核对导出格式。',
            'mixed_scope': '文件包含多个账户或无法核实的结算币种，请核对表头并按账户导出。',
            'input_size': '文件不能超过 4 MB。',
            'column_count': '列数不符，请核对导出格式。',
            'header': '表头不符，请核对导出格式。',
            'layout_header': '表头中存在空列名、重复列名或无效字符。',
            'unexpected_record': '表头或页尾可能包含交易，请核对导出格式。',
            'date': '日期与示例不符。',
            'encoding': '请核对文件编码。',
            'amount': '请检查金额和小数点。',
        }.get(code, '无法按此格式读取，请检查列顺序、日期和金额。')
        if match := re.fullmatch(r'\(row ([1-9][0-9]{0,5})\)', position):
            message = f'第 {match[1]} 条记录，{message}'
        raise WalletError(message, 'file') from None


def trial_preview(form, data):
    facts, warnings = _read_export(form, data)
    rows = facts['transactions']
    return dict(currency=facts['currency'], count=len(rows), observed=facts['coverage']['observed'],
                sample=[{key:r[key] for key in ('row', 'booking_date', 'account_delta')} for r in rows[:5]],
                **statements._flow_totals(facts), **warnings)


def import_csv(root, form, data, services, *, confirm):
    from core.adapters.upload_files import file_snapshot
    from core.source_upload_state import UploadError
    from core.application import upload_commands

    owner = form.pop('account_id', '')
    month = form.pop('month', '')
    token = form.pop('preview_token', '') if confirm else None
    replace = form.pop('replace_version', None) if confirm else None
    confirmed_format = form.pop('confirm_format_id', None) if confirm else None
    if not MONTH.fullmatch(month) or month == '9999-12' or not re.fullmatch('acct-[0-9]{4,}', owner):
        raise WalletError('请选择账户和月份。', 'account_id')
    if confirm and not re.fullmatch('[0-9a-f]{64}', token):
        raise WalletError(_STALE, 'preview_token', 409)
    (layout, facts, header), warnings = _read_export(form, data, inspect=True)
    if confirm and confirmed_format != (form['format_id'] if warnings else None):
        raise WalletError('请重新核对账单格式和收支方向。', 'confirm_format_id', 409)
    unit = form['currency']
    if facts['currency'] != unit:
        raise WalletError('账单币种与账户不符。', 'currency')
    target = next((a for a in _target_rows(root, services.queries) if a['account_id'] == owner), None)
    if (not target or not target['can_link'] or target['product'] != form['product']
            or unit not in target['currencies'] or month < target['start_month']):
        raise WalletError('账户、币种或月份不可用。', 'account_id', 409)
    identity = facts['identity_evidence']
    options = dict(currency=unit, identity=identity, mapping=layout)
    try:
        if confirm:
            return services.upload_commands.save(root, month, catalog.LOCAL, 'statement.csv', data,
                account_id=owner, preview_token=token, expected_version=replace,
                overwrite=replace is not None, **options)
        view = statements.preview(root, month, catalog.LOCAL, owner, data, review=True,
                                  queries=services.queries, **options)
        if not view['can_save']:
            raise WalletError(view['detail'], 'file')
        path = statements._target(root, month, catalog.LOCAL, owner)
        summary = view['statement_summary']
        upload_commands._community_manifest(root, month, path, summary['file_sha256'], len(data))
        if path.exists():
            version, checksum = file_snapshot(path)
            if checksum != summary['file_sha256']:
                view['replace_version'] = version['version']
        return dict(view, header=header, month=month, **warnings,
                    identity_hint='****' + identity[-4:] if identity and len(identity) > 4 else None)
    except StatementError as exc:
        raise WalletError(str(exc), 'file', 409) from None
    except UploadError as exc:
        raise WalletError(str(exc), exc.field, exc.status) from None


def selection(body):
    if not isinstance(body, dict) or set(body) != _SELECTION:
        raise WalletError('请选择账单格式。', 'format_id')
    key, rev, checksum = body['format_id'], body['revision'], body['mapping_sha256']
    if (not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9-]{0,63}', key)
            or type(rev) is not int or not 0 < rev < 2**31
            or not isinstance(checksum, str) or not re.fullmatch('[0-9a-f]{64}', checksum)):
        raise WalletError('请选择有效的账单格式。', 'format_id')
    return key, rev, checksum


def _provider(key):
    return 'csv_' + key.replace('-', '_')


def _target_rows(root, queries):
    saved = account_identity.load(root)
    if not saved:
        return []
    actual = account_identity.ensure(root, write=False)
    owners = unique_owners(actual)
    declared = declarations(list_accounts(root))
    native = (n26_binding.get_binding(root) or {}).get('account_id')
    tracked = {item['account_id']: item for item in managed_accounts.records(root)}
    stored = statements.stored(root)
    targets = []
    floor = None
    for row in actual:
        account_id = row['id']
        if not account_identity.by_id(saved, account_id) or account_id == native:
            continue
        product = 'credit_card' if row['type'] == 'credit' else 'deposit'
        options = currency_options(row, declared, product)
        if not options:
            continue
        current = stored.get(account_id)
        if current and current['provider'] == catalog.LOCAL and not current.get('confirmed_rule'):
            continue
        managed = tracked.get(account_id, {})
        if floor is None:
            from core.application.month_status import current_month
            floor = current_month(root, queries=queries) or date.today().isoformat()[:7]
        first = max(floor, managed.get('start_date', '')[:7],
                    min(declared[a]['date'][:7] for a in options.values()))
        binding = statements.public_binding(current, root=root) if current else None
        if binding:
            binding['withdrawn'] = bool(binding.get('mapping_sha256') and catalog.revoked(
                binding['format_id'], binding['mapping_revision'], binding['mapping_sha256']))
        stop_month = sources.scheduled_stop(root, account_id)
        unique = all(owners.get(a) is row for a in options.values())
        target = dict(account_id=account_id, name=row['name'], product=product, currencies=list(options),
                      start_month=max(first, binding['start_month'] if binding else stop_month or ''),
                      stop_month=stop_month,
                      binding=binding, can_link=unique, pending_format=managed.get('pending_format'))
        if not unique:
            target['reason'] = '请先核对账户归属。'
        targets.append(target)
    return targets


def _references(root):
    return {key for key, _, _ in statements.references(root)}


def directory(root, queries, snapshot=None):
    snap = format_store.snapshot() if snapshot is None else snapshot
    status = {'invalid': 'unavailable', 'not_published': 'unconfigured'}.get(snap['status'], snap['status'])
    locked = _references(root) if any(row.get('installed_revision') for row in snap['formats']) else set()
    formats = []
    for row in snap['formats']:
        key = row['format_id']
        provider = _provider(key)
        if provider in catalog._bundled() or provider == catalog.LOCAL:
            continue
        formats.append({**row, 'provider': provider,
                        'can_remove': bool(row.get('installed_revision')) and key not in locked})
    return dict(status=status, revision=snap['revision'],
                formats=formats, accounts=_target_rows(root, queries))


def remove(root, pin):
    roots = {Path(root).resolve()}
    home = workspaces.data_home().resolve()
    for row in workspaces.ledgers():
        candidate = home / 'ledgers' / row['id']
        if row['id'] == 'main':
            candidate = Path(row['root'])
            if not candidate.is_absolute() or workspaces.main_root(root) != candidate:
                raise WalletError('请先核对主账本目录。', 'format_id', 409)
        if candidate.resolve() != candidate or str(candidate) != row['root'] or not candidate.is_dir():
            raise WalletError('请先核对账本目录。', 'format_id', 409)
        roots.add(candidate)
    for path in roots:
        if pin[0] in _references(path):
            raise WalletError('此格式仍有关联记录，无法移除。', 'format_id', 409)
    return format_store.remove(*pin)


def _installed(pin):
    selected = format_store.installed().get(_provider(pin[0]))
    if selected and (selected[0]['revision'], selected[0]['mapping_sha256']) == pin[1:]:
        return selected
    return None


def read_selection(form, data, confirm):
    required = _SELECTION | {'account_id','currency','start_month','action'}
    if confirm:
        required.add('preview_token')
    if (not required <= form.keys() <= required | {'expected_binding'}
            or form['action'] not in ('link', 'update') or not MONTH.fullmatch(form['start_month'])
            or not re.fullmatch('acct-[0-9]{4,}', form['account_id'])
            or not re.fullmatch('[A-Z]{3}', form['currency'])
            or not re.fullmatch('[1-9][0-9]{0,9}', form['revision'])):
        raise WalletError('请核对账户、币种和首期月份。', 'account_id')
    if not 0 < len(data) <= _LIMIT:
        raise WalletError('请选择不超过 4 MiB 的 CSV 账单。', 'file')
    pin = selection(dict(format_id=form['format_id'], revision=int(form['revision']),
                         mapping_sha256=form['mapping_sha256']))
    if _provider(pin[0]) in catalog._bundled():
        raise WalletError(_STALE, 'format_id', 409)
    cached = _installed(pin)
    if cached is not None:
        item, raw = cached
    else:
        item = next((x for x in format_store.snapshot()['formats'] if x['format_id'] == pin[0]), None)
        if not item or (item['revision'], item['mapping_sha256']) != pin[1:]:
            raise WalletError(_STALE, 'format_id', 409)
        raw = format_store.fetch(*pin)
    try:
        meta, raw = catalog.external_definition(item, raw)
        facts = statements._parse(meta, raw, data, form['currency'])
    except StatementError as exc:
        raise WalletError(str(exc), 'file') from None
    body = dict(provider=_provider(pin[0]), start_month=form['start_month'], currency=form['currency'],
                action=form['action'], mapping_revision=pin[1], mapping_sha256=pin[2])
    if 'expected_binding' in form:
        body['expected_binding'] = form['expected_binding']
    if facts['identity_evidence']:
        body['identity'] = facts['identity_evidence']
    return pin, body, (meta, raw)


def check_or_link(root, form, data, selected, queries, confirm):
    pin, body, definition = selected
    key = form['account_id']
    view = sources.preview_change(root, key, body, data, queries=queries, definition=definition)
    if not view['can_save']:
        raise WalletError(view.get('detail') or _STALE, 'file', 409)
    summary = view['statement_summary']
    state = statements._read_bindings(root)
    revision = state.get('receipts', {}).get(key)
    row = sources.account_row(root, key)
    proof = digest([root_key(root), key, row, revision, body, sha256(data).hexdigest(), view])
    token = hmac.digest(_KEY, proof.encode(), 'sha256').hex()
    if not confirm:
        identity = body.get('identity')
        hint = ('****' + identity[-4:]) if identity and len(identity) > 4 else ('****' if identity else None)
        return dict(account_id=key, currency=body['currency'], start_month=body['start_month'],
                    preview_token=token, identity_hint=hint, record_count=summary['transaction_count'],
                    inflow=summary['inflow'], outflow=summary['outflow'], preview_rows=view['preview_rows'])
    if not re.fullmatch('[0-9a-f]{64}', form['preview_token']) or not hmac.compare_digest(form['preview_token'], token):
        raise WalletError(_STALE, 'preview_token', 409)
    if _installed(pin) is None:
        format_store.install(*pin)
    result = sources.change_locked(root, key, body, queries=queries)
    return dict(account_id=key, upload_href=result['provider']['upload_href'])


def stop(root, body, queries):
    if not isinstance(body, dict) or set(body) != {'account_id','expected_binding','start_month'} or not all(
            isinstance(v, str) and v for v in body.values()):
        raise WalletError('请选择账户和生效月份。', 'account_id')
    key = body['account_id']
    binding = sources.current_binding(root, key)
    if not binding or not binding.get('mapping_sha256'):
        raise WalletError('账单关联已变化，请刷新。', 'expected_binding', 409)
    change = {k:binding[k] for k in ('provider','currency','mapping_revision','mapping_sha256')}
    change.update(action='stop', start_month=body['start_month'], expected_binding=body['expected_binding'])
    return sources.change_locked(root, key, change, queries=queries)
