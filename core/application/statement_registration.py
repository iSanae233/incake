"""One read-only review and one authenticated command for a first statement."""
from datetime import date
from hashlib import sha256
import hmac
from pathlib import Path
import re
import secrets

from core import community_statements as statements
from core.application import managed_accounts, statement_formats, corrections
from core.contracts.errors import WalletError
from core.contracts.period import MONTH
from core.contracts.source_evidence import digest

_KEY = secrets.token_bytes(32)
_STALE = '账户或原件状态已变化，请刷新后核对。'


def _csv(root, form, filename, data, services, catalog, start):
    if not filename.lower().endswith('.csv') or not 0 < len(data) <= 4 * 1024**2:
        raise WalletError('请选择一份不超过 4 MiB 的 CSV 账单。', 'file')
    options = {k:v for k,v in form.items() if k not in ('month', 'name')}
    (layout, facts, header), warnings = statement_formats._read_export(options, data, inspect=True, registration=True)
    meta, _ = catalog.local_definition(layout.raw)
    if statements._review_reason(meta) or statements.revoked(meta):
        raise WalletError('此格式尚不能用于添加账户。', 'format_id', 409)
    months = sorted({r['booking_date'][:7] for r in facts['transactions']})
    if not months:
        raise WalletError('文件中没有可接收的流水。', 'file')
    month = form.get('month', months[-1])
    if month not in months or not MONTH.fullmatch(month) or month == '9999-12':
        raise WalletError('请选择文件中实际包含的月份。', 'month')
    selected, outside = statements._select_month(month, facts)
    entries = statements.entry_view(selected)
    units = entries['currencies']
    settings = managed_accounts.settings(root, queries=services.queries)
    if not set(units) <= set(settings['currencies']):
        raise WalletError('账本不支持结单中的全部结算币种，请先核对币种设置。', 'currency')
    item = managed_accounts.validate(dict(name=form.get('name'), product=options['product'], currency=units[0],
                                          start_date=month+'-01'), settings['currencies'], start)
    identity = facts['identity_evidence']
    if identity:
        if any(c in identity for c in '*•…'):
            raise WalletError('账单中的账户标识不完整。', 'identity')
        if any(b['identity_digest'] == digest([catalog.LOCAL, identity])
               for b in statements._all_records(statements._read_bindings(root))):
            raise WalletError('本方账号已关联其他账户，请从原账户接收。', 'identity', 409)
    summary = statements._summary(month, selected, meta, data)
    summary.update(**statements._flow_totals(selected), product=item['product'],
                   identity_source='file' if identity else 'selected',
                   currency_source='selected' if meta['currency_required'] else 'file')
    if outside is not None:
        summary['outside_month_count'] = outside
    view = dict(name=item['name'], month=month, months=months, header=header, **entries, **warnings,
                product=item['product'], statement_summary=summary,
                identity_hint='****' + identity[-4:] if identity and len(identity)>4 else None)

    def run(stage, version):
        body = dict(name=item['name'], product=item['product'], currency=units[0], start_date=month+'-01',
                    request_id=secrets.token_hex(32), rev=managed_accounts.settings(stage, queries=services.queries)['rev'])
        owner = managed_accounts._submit(stage, body, False, services.queries, statement_units=units)['account_id']
        args = dict(currency=units[0], identity=identity, mapping=layout)
        checked = statements.preview(stage, month, catalog.LOCAL, owner, data, review=True,
                                     queries=services.queries, **args)
        if not checked['can_save']:
            raise WalletError(checked['detail'], 'file', 409)
        accepted = checked['statement_summary']
        if (summary != {k:v for k,v in accepted.items() if k != 'binding_digest'}
                or checked['entries'] != entries['entries']):
            raise WalletError(_STALE, 'preview_token', 409)
        result = services.upload_commands.save(stage, month, catalog.LOCAL, 'statement.csv', data,
            account_id=owner, preview_token=checked['preview_token'], **args)
        if result['statement_summary'] != accepted:
            raise WalletError(_STALE, 'file', 409)
        return owner
    return view, run


def _native(root, form, filename, data, services, store):
    from core.application import native_registration as native
    if not 0 < len(data) <= 8 * 1024**2:
        raise WalletError('请选择一份不超过 8 MiB 的银行 PDF。', 'file')
    if 'account_id' not in form:
        view = native.preview(root, form, filename, data, services)
        return view, None, lambda stage, version: native.commit(stage, form, filename, data, services, view)
    owner, month = form['account_id'], form.get('month', '')
    if (set(form) != {'account_id','month','channel'} or not MONTH.fullmatch(month) or month == '9999-12'
            or store.native_channels(root).get(owner) != form['channel']):
        raise WalletError('请核对所选银行、账户和月份。', 'account_id', 409)
    view = native.review(root, form, filename, data, services)
    view['account_id'] = owner
    target = native.target(root, form, services)
    path = store._file(root, f'imports/{month}/{target}')
    receipts = store.upload_receipts(path.parent)
    if receipts is None or (target in receipts) != path.exists():
        raise WalletError(_STALE, 'file', 409)
    if path.exists():
        stamp, checksum = store.file_snapshot(path)
        receipt = receipts[target]
        if (not isinstance(receipt, dict) or receipt.get('sha256') != checksum
                or receipt.get('size') != stamp['size'] or receipt.get('source_account_id') != owner):
            raise WalletError(_STALE, 'file', 409)
        if checksum == sha256(data).hexdigest():
            raise WalletError('本月已接收过这份账单。', 'file', 409)
        view['replace_version'] = stamp['version']
    def run(stage, version):
        native.save_month(stage, form, filename, data, services, view, replace_version=version)
        return owner
    return view, target, run


def _basis(root, month, form, filename, checksum, view, store):
    stamp = root.stat()
    files = [*store.INPUTS, store.RECEIPTS, f'imports/{month}/{store.UPLOAD_MANIFEST}', 'facts.seq']
    return digest([str(root), stamp.st_dev, stamp.st_ino, {**form, 'month': month}, filename, checksum,
                   view, [store._hash(store._read(root, name)) for name in files]])


def register(root, form, filename, data, services, *, confirm, store, catalog, registration_start):
    root = Path(root).resolve()
    token = form.pop('preview_token', '') if confirm else ''
    conflict = form.pop('confirm_format_id', None) if confirm else None
    replace = form.pop('replace_version', None) if confirm else None
    if confirm and not re.fullmatch('[0-9a-f]{64}', token):
        raise WalletError(_STALE, 'preview_token', 409)
    start = registration_start(root)
    channel = form.get('channel', catalog.LOCAL)
    if 'channel' not in form:
        view, run = _csv(root, form, filename, data, services, catalog, start)
        target = None
    elif channel in store.NATIVE:
        view, target, run = _native(root, form, filename, data, services, store)
    else:
        raise WalletError('请选择可核实的银行账单。', 'channel')
    month = view['month']
    if (not MONTH.fullmatch(month) or month > date.today().isoformat()[:7]
            or month < (start or '') or form.get('month', month) != month):
        raise WalletError('请核对结单月份及账本开始时间。', 'month')
    affected = sorted({month} | {r['booking_date'][:7] for r in view['entries']})
    checksum = sha256(data).hexdigest()
    store.check_duplicate(root, checksum, len(data), owner=form.get('account_id'))
    corrections.guard_closed(root, affected, queries=services.queries)
    proof = _basis(root, month, form, filename, checksum, view, store)
    signature = hmac.digest(_KEY, proof.encode(), 'sha256').hex()
    if not confirm:
        return dict(view, preview_token=signature, can_save=True)
    if not hmac.compare_digest(signature, token):
        raise WalletError(_STALE, 'preview_token', 409)
    if conflict != (form['format_id'] if view.get('format_conflicts') else None):
        raise WalletError('请核对账单格式和收支方向。', 'confirm_format_id', 409)
    if replace != view.get('replace_version'):
        raise WalletError('请核对被替换的原件。', 'replace_version', 409)

    def recheck():
        services.publication.require(root, write=True, settle_stale=False)
        services.assert_ready(root)
        if (_basis(root, month, form, filename, checksum, view, store) != proof
                or services.run_queries.active(root)):
            raise WalletError(_STALE, 'preview_token', 409)
        store.check_duplicate(root, checksum, len(data), owner=form.get('account_id'))
        corrections.guard_closed(root, affected, queries=services.queries)
    try:
        owner = store.commit(root, month, channel, data, run, target=target, recheck=recheck)
    finally:
        services.queries.invalidate(root)
    return dict(account_id=owner, **{key:view[key] for key in (
        'name', 'month', 'product', 'currencies', 'currency_mode', 'statement_summary')})
