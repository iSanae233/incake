"""Review native bank PDFs, then install a confirmed receipt on a disposable stage."""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from core import account_identity, accounts_registry, community_statements, n26_binding
from core.application import account_booking as booking, account_setup, channel_catalogue
from core.application import managed_accounts, statement_sources, upload_commands
from core.contracts import request_memo
from core.contracts.errors import WalletError
from core.contracts.importer_versions import IMPORTER_VERSIONS
from core.contracts.period import MONTH
from core.contracts.statement_csv import StatementError
from core.domain.statement_accounts import declarations
from core.statement_ownership import inspect_month


CHANNELS = frozenset({'boc', 'hsbc', 'za', 'n26'})
_WORKER = Path(__file__).resolve().parents[2] / 'importers' / 'registration_pdf.py'
_INVALID = '无法按所选银行的账单格式核实文件、日期或收支，请重新选择原始 PDF。'
_CONFLICT = '已有关联账户或原件，请先核对原账户，不能重复添加。'


def _inspect(channel, filename, data):
    if channel not in CHANNELS:
        raise WalletError('请选择支持的银行。', 'channel')
    if (Path(filename or '').suffix.lower() != '.pdf' or not data.startswith(b'%PDF-')
            or len(data) > upload_commands.MAX_UPLOAD_BYTES):
        raise WalletError('请选择不超过 8 MiB 的银行 PDF 结单。', 'file')
    try:
        # Own the temporary directory in the parent so a parse timeout also
        # removes the original. Importers can log balances on stderr.
        with tempfile.TemporaryDirectory(prefix='incake-review-') as folder:
            path = Path(folder) / 'preview.pdf'
            path.write_bytes(data)
            result = subprocess.run(
                [sys.executable, '-IB', str(_WORKER), channel, str(path)], cwd=folder,
                env={'LEDGER_DATA_HOME': folder, 'LEDGER_ROOT': folder, 'HOME': folder},
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=45, check=True)
            facts = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise WalletError('无法完成 PDF 试读，请检查文件或稍后重试。', 'file') from None
    if facts.get('error') == 'encrypted':
        raise WalletError('这份 PDF 已加密，请在本机解密后重新选择。', 'file')
    if 'error' in facts:
        raise WalletError(_INVALID, 'file')
    return facts


def _view(form, name, facts, data, supported, *, start=None):
    channel = form['channel']
    all_entries = facts['entries']
    months = ([facts['month']] if facts['month'] else
              sorted({item['booking_date'][:7] for item in all_entries}))
    month = form.get('month', months[-1])
    if month not in months or month == '9999-12' or not MONTH.fullmatch(month):
        raise WalletError('结单期间与所选月份不符。', 'month')
    entries = [dict(row=n, **item) for n, item in enumerate(all_entries, 1)
               if channel != 'boc' or item['booking_date'][:7] == month]
    days = [item['booking_date'] for item in entries]
    if days and min(days) < (start or month + '-01'):
        raise WalletError('账单含开始记账日前的交易，请核对首期月份。', 'month')
    if days and (max(days)[:7] > month or channel == 'za' and min(days)[:7] != month):
        raise WalletError('结单交易与所列期间不符，请核对文件。', 'month')
    # Only cash postings and balances establish settlement currencies.
    # For instance, a CNY card purchase charged in HKD has no CNY posting.
    units = list(dict.fromkeys([e['currency'] for e in entries] + list(facts['closing'])))
    if not units or not set(units) <= set(supported):
        raise WalletError('账单中有账户或账本尚未支持的币种，请先核对。', 'currency')
    if 'currency' in form and units != [form['currency']]:
        raise WalletError('所选币种与结单中的结算币种不符。', 'currency')
    single = len(units) == 1
    unit = units[0] if single else None
    summary = dict(format_id=channel, reader_version=IMPORTER_VERSIONS[channel],
                   product='deposit', file_sha256=sha256(data).hexdigest(),
                   transaction_count=len(entries), outside_month_count=len(all_entries) - len(entries),
                   currency=unit, currency_source='file',
                   identity_source='file' if channel in ('boc', 'n26') else 'selected',
                   observed=dict(start=min(days), end=max(days)) if days else None,
                   complete=channel == 'n26', opening=facts['opening'].get(unit),
                   closing=facts['closing'].get(unit))
    summary.update(community_statements._flow_totals(
        dict(transactions=entries, currencies=None if single else units)))
    for total in summary.get('currency_totals', []):
        total['closing'] = facts['closing'].get(total['currency'])
    hint = facts.get('tail') or form.get('tail')
    return dict(can_save=True, name=name, product='deposit', month=month, months=months,
                identity_hint='****' + hint if hint else None, header=None, entries=entries,
                currency_mode='single' if single else 'multi', currencies=units,
                statement_summary=summary)


def _check_identity(channel, fields, facts):
    if channel == 'n26':
        if fields and fields.get('iban_digest') != facts['iban_digest']:
            raise WalletError('N26 结单的本户 IBAN 与已确认账户不符。', 'account_id', 409)
        return
    for key in ('tail', 'transfer_tail'):
        expected = fields.get(key)
        if key == 'transfer_tail' and not expected:
            expected = fields.get('tail')
        if key == 'tail' and channel == 'boc' and not expected:
            expected = facts.get(key)
        if facts.get(key) and facts[key] != expected:
            raise WalletError('结单本户尾号与账户资料不一致，请核对。', key)


def _new_bank(root, form, view, services):
    asset = dict(channel=form['channel'], label=view['name'],
                 tail=form.get('tail') or view['identity_hint'][-4:])
    if form.get('transfer_tail'):
        asset['transfer_tail'] = form['transfer_tail']
    doc = services.read_setup(root)
    old = doc.get('assets') or []
    key = account_setup.instance_key(asset)
    if (not isinstance(old, list) or any(not isinstance(a, dict) for a in old)
            or key in account_identity.index_by_instance(account_identity.generate(root))):
        raise WalletError(_CONFLICT, 'tail', 409)
    try:
        clean, pending_secrets = account_setup.prepare(
            root, [*old, asset], read_setup=services.read_setup,
            currencies=services.queries.report_files.policy_files.currencies)
        if pending_secrets:
            raise WalletError('请先在账户设置中迁移旧版密码。', 'account_id', 409)
        decl, = account_setup.account_decls_for([clean[-1]], view['month'] + '-01')
        decl['currencies'] = view['currencies']
        plan = booking.plan_template_accounts(root, [decl])
    except (account_setup.SetupError, booking.BookingError) as exc:
        raise WalletError('账户模板与本账本的现有资料冲突，请先核对。', exc.field, 409) from None
    if plan['skipped'] or len(plan['create']) != 1:
        raise WalletError(_CONFLICT, 'tail', 409)
    # The production BOC reader resolves the debit card through the shared
    # card table. A second bank with the same suffix suppresses that lookup.
    if any(a.get('channel') == 'boc' and a.get('tail') == asset['tail'] for a in clean):
        cards = services.native_card_accounts(root, assets=clean)
        if asset['tail'] not in cards.get('Assets:CN', {}).get('BOC', ()):
            raise WalletError('此尾号对应多张银行卡，无法核实中行结单归属。', 'tail', 409)
    # Retain the existing setup verbatim at record level. Never normalize or
    # migrate unrelated assets as a side effect of receiving a new statement.
    return dict(doc, assets=[*old, clean[-1]]), key, plan['create']


def _statements(root, month, channel, *, paths=None):
    try:
        result = inspect_month(root, month, paths=paths)
    except StatementError:
        raise WalletError('请先核对原件归属。', 'account_id', 409) from None
    for original in result.errors:
        if (channel_catalogue.owner_of(original)[0] or {}).get('id') == channel:
            raise WalletError('已有结单的归属无法核实，请先核对。', 'account_id', 409)
    return result


def _guard_unbound(root, channel):
    # A new source must not silently adopt previously unassigned originals,
    # including files from another month without a receipt.
    folder = Path(root).resolve() / 'imports'
    if folder.is_symlink():
        raise WalletError('结单目录异常。', 'file', 409)
    for period in folder.glob('*'):
        if not MONTH.fullmatch(period.name):
            continue
        if period.is_symlink():
            raise WalletError('结单目录异常。', 'file', 409)
        files = [p for p in period.glob('*') if p.name.lower().startswith(channel + '-')
                 and (channel_catalogue.owner_of(p.name)[0] or {}).get('id') == channel]
        if not files:
            continue
        if channel == 'n26':
            raise WalletError(_CONFLICT, 'account_id', 409)
        found = _statements(root, period.name, channel, paths=files)
        if any(p.name not in found.bound for p in files):
            raise WalletError(_CONFLICT, 'account_id', 409)


def preview(root, form, filename, data, services):
    channel = form.get('channel')
    allowed = {'channel', 'name', 'month', 'currency'}
    if channel in ('hsbc', 'boc', 'za'):
        allowed.add('tail')
    if channel == 'hsbc':
        allowed.add('transfer_tail')
    if channel not in CHANNELS or not {'channel', 'name'} <= form.keys() <= allowed:
        raise WalletError('请核对所选银行和账户资料。', 'channel')
    for key in ('tail', 'transfer_tail'):
        if (form.get(key) or key == 'tail' and channel in ('hsbc', 'za')) and not re.fullmatch(
                '[0-9]{4}', form.get(key, '')):
            raise WalletError('请填写后四位数字。', key)
    try:
        name = accounts_registry._clean_name(form['name'])
    except accounts_registry.RegistryError as exc:
        raise WalletError(str(exc), 'name') from None
    facts = _inspect(channel, filename, data)
    _check_identity(channel, {} if channel == 'n26' else form, facts)
    supported = managed_accounts.settings(root, queries=services.queries)['currencies']
    view = _view(form, name, facts, data, supported)
    managed_accounts.validate(dict(name=name, product='deposit', currency=view['currencies'][0],
                                    start_date=view['month'] + '-01'), supported, None)
    if channel == 'n26':
        if n26_binding.get_binding(root) is not None:
            raise WalletError(_CONFLICT, 'account_id', 409)
    else:
        _new_bank(root, form, view, services)
    _guard_unbound(root, channel)
    return view


def _bound(root, form):
    channel, month, owner = form.get('channel'), form.get('month', ''), form.get('account_id', '')
    if (set(form) != {'channel', 'account_id', 'month'} or channel not in CHANNELS
            or not MONTH.fullmatch(month) or month == '9999-12'
            or not account_identity.ID_RE.fullmatch(owner)):
        raise WalletError('请选择要接收结单的账户和月份。', 'account_id')
    row = statement_sources.account_row(root, owner)
    if row['status'] != 'active' or row.get('deleting') or len(row['beancount_accounts']) != 1:
        raise WalletError('所选账户不可用。', 'account_id', 409)
    account, = row['beancount_accounts']
    decl = declarations(booking.list_accounts(root)).get(account)
    if not decl or decl['date'][:7] > month:
        raise WalletError('请核对账户的开始记账月份。', 'month', 409)
    if channel == 'n26':
        binding = n26_binding.get_binding(root)
        if (not binding or binding['account_id'] != owner or binding['account'] != account
                or month < binding['start_month'] or not n26_binding.eligible(row)):
            raise WalletError('请选择已关联 N26 月结单的账户。', 'account_id', 409)
        return row, decl, binding
    assets = [a for a in account_setup.valid_assets(root)
              if account_setup.instance_key(a) == account_setup.instance_key(row['source'])]
    if (row['source'].get('channel') != channel or len(assets) != 1
            or account_setup.asset_accounts(assets[0]) != [account]):
        raise WalletError('所选银行和账户不一致。', 'account_id', 409)
    return row, decl, assets[0]


def target(root, form, services):
    row, _, _ = _bound(root, form)
    channel, month = form['channel'], form['month']
    definition = channel_catalogue.by_id(channel)
    if channel == 'n26':
        return channel_catalogue.target_name(definition, month)
    statements = _statements(root, month, channel)
    count = sum(a.get('channel') == channel for a in account_setup.valid_assets(root))
    return statements.target(definition, month, row['id'], count > 1)


def review(root, form, filename, data, services):
    row, decl, fields = _bound(root, form)
    facts = _inspect(form['channel'], filename, data)
    _check_identity(form['channel'], fields, facts)
    supported = managed_accounts.settings(root, queries=services.queries)['currencies']
    return _view(dict(form, tail=fields.get('tail')), row['name'], facts, data,
                 set(decl['currencies']) & set(supported),
                 start=decl['date'])


def save_month(stage, form, filename, data, services, view, *, replace_version):
    try:
        saved = services.upload_commands.save(
            stage, view['month'], form['channel'], filename, data, account_id=form['account_id'],
            overwrite=replace_version is not None, expected_version=replace_version)
    except upload_commands.UploadError as exc:
        raise WalletError(str(exc), exc.field, exc.status) from None
    if saved.get('unchanged') or saved.get('duplicate_of') or saved.get('account_id') != form['account_id']:
        raise WalletError(_CONFLICT, 'file', 409)
    return saved


def commit(stage, form, filename, data, services, view):
    """Call only inside the registration publication boundary after a fresh preview."""
    channel, month = form['channel'], view['month']
    with request_memo.fresh():
        # Freeze IDs computed from a legacy chart before adding a channel.
        # Inserting a channel can otherwise shift every unsaved manual ID.
        managed_accounts._register(stage)
        if channel == 'n26':
            facts = _inspect(channel, filename, data)
            body = dict(rev=managed_accounts.settings(stage, queries=services.queries)['rev'],
                        request_id='n26-' + sha256(data).hexdigest(), name=view['name'],
                        product='deposit', currency='EUR', start_date=month + '-01')
            item = managed_accounts.create(stage, body, queries=services.queries)
            owner = item['account_id']
            row = statement_sources.account_row(stage, owner)
            n26_binding.attach(stage, row, month)
            observation = dict(account_id=owner, account=item['account'], iban_digest=facts['iban_digest'],
                               iban_tail=facts['tail'])
            n26_binding.confirm(stage, owner, month, facts['iban_digest'], observation)
        else:
            doc, key, decls = _new_bank(stage, form, view, services)
            # Append validated, server-owned template rows like other newly
            # managed accounts. Preserve both handwritten and generated blocks.
            managed_accounts._append(stage, booking.render_accounts_block(decls))
            services.write_setup(stage, doc)
            services.queries.invalidate(stage)
            registered = managed_accounts._register(stage)
            row = account_identity.index_by_instance(registered).get(key)
            if not row or row['status'] != 'active' or row['beancount_accounts'] != [decls[0]['account']]:
                raise WalletError('无法核实账户登记，请核对账户资料。', 'account_id', 409)
            owner = row['id']
        fields = dict(channel=channel, account_id=owner, month=month)
        _bound(stage, fields)
        save_month(stage, fields, filename, data, services, view, replace_version=None)
        return owner
