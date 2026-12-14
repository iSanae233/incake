"""Local MCP tools for ordinary receipts, payments and voucher annotations."""
from decimal import Decimal
import json
import re
import time
from uuid import uuid4

from core.contracts import write_receipt as wire
from core.contracts.legacy_hash import correction_digest
from core.contracts.errors import CorrectionError


def _object(properties, required):
    return dict(type='object', properties=properties, required=required, additionalProperties=False)


def _string(limit, **options):
    return dict(type='string', minLength=1, maxLength=limit, **options)


DAY = _string(10, pattern=r'^\d{4}-\d{2}-\d{2}$')
MONTH = _string(7, pattern=r'^\d{4}-\d{2}$')
KIND = dict(type='string', enum=['income', 'expense'])
AMOUNT = _string(24, pattern=r'^[0-9]{1,15}(\.[0-9]{1,8})?$')
REQUEST = _string(80, pattern=r'^[A-Za-z0-9_-]+$',
                  description='同一次请求固定使用此键；两笔相同消费请分别给出不同键。')
DRAFT = _string(36, pattern=r'^cor-[0-9a-f]{32}$')
REVIEW = _string(64, pattern=r'^[0-9a-f]{64}$')
ENTRY_FIELDS = dict(date=DAY, kind=KIND, account_id=_string(160), category=_string(160),
                    currency=_string(16), amount=AMOUNT,
                    payee=dict(type='string', maxLength=180), note=dict(type='string', maxLength=500))
REQUIRED_ENTRY = ['date', 'kind', 'account_id', 'category', 'currency', 'amount']
REASON = dict(code='other', text='登记一笔日常收支')
OBSERVED = dict(observation_schema=wire.OBSERVATION_SCHEMA)


def _fail(message, field=None):
    raise CorrectionError(message, field=field, code='daily_entry_scope', status=409)


def _select(data, keys):
    return {key: data[key] for key in keys if key in data}


def _literal(value):
    # User and ledger text must stay on its own line in the native confirmation.
    return json.dumps(value, ensure_ascii=False)


def find_transactions(api, date_from, date_to, query=None, account=None, page=1, limit=15):
    filters = {k: v for k, v in dict(q=query, account=account).items() if v is not None}
    data = api.get('/api/transactions', date_from=date_from, date_to=date_to, page=page, size=limit, **filters)
    fields = ('date', 'id', 'source', 'payee', 'display_title', 'display_narration', 'account', 'kind',
              'category_cn', 'amt', 'ccy', 'cash_components', 'note')
    rows = [_select(row, fields) for row in data['rows']]
    return {**_select(data, ('date_range', 'page', 'pages', 'size', 'total')), 'rows': rows}


def _options(api, date, kind, account_id=None, currency=None):
    params = dict(date=date, kind=kind, months=date[:7])
    params.update({k: v for k, v in dict(account_id=account_id, currency=currency).items() if v is not None})
    data = api.get('/api/corrections/options', **params)
    options = data['manual_options']
    category_root = 'Income' if kind == 'income' else 'Expenses'
    return dict(mode=data['capabilities']['manual_create_mode'],
                source_accounts=[_select(row, ('account', 'name', 'currencies'))
                                 for row in options['source_accounts'] if row['allowed']],
                categories=[_select(row, ('account', 'name')) for row in options['categories']
                            if row['root'] == category_root],
                currencies=options['currencies'], validation_issues=options['validation_issues'])


def entry_options(api, date, kind, account_id=None, currency=None, query=None, offset=0, limit=25):
    choices = _options(api, date, kind, account_id, currency)
    result = _select(choices, ('mode', 'currencies', 'validation_issues'))
    needle = (query or '').casefold()
    for key in ('source_accounts', 'categories'):
        rows = [row for row in choices[key] if any(needle in row[field].casefold() for field in ('name', 'account'))]
        result[key] = rows[offset:offset + limit]
        result[key + '_total'] = len(rows)
    return result


def _ordinary_options(api, entry):
    choices = _options(api, entry['date'], entry['kind'], entry['account_id'], entry['currency'])
    if choices['mode'] != 'direct':
        _fail('该日期影响已发行期间，请在 Ledger 的更正流程查看影响。', 'date')
    if choices['validation_issues']:
        issue = choices['validation_issues'][0]
        _fail(issue['detail'], issue['field'])
    source = next((a for a in choices['source_accounts'] if a['account'] == entry['account_id']), None)
    category = next((c for c in choices['categories'] if c['account'] == entry['category']), None)
    if not source or not category or entry['currency'] not in choices['currencies']:
        _fail('请选择该日期、币种下有效的资金科目及日常收支类别。')
    return source['name'], category['name']


def _proof(data, intent, command):
    receipt = data.get('receipt')
    if not receipt:
        return None
    binding = data['receipt_scope']
    if (receipt['schema'] != wire.WRITE_SCHEMA or receipt['intent_id'] != intent
            or receipt['command'] != command or receipt['ledger'] != binding['ledger']
            or receipt['target'] != binding['target']):
        _fail('回执与本次操作不符，请核对原账本及操作记录。')
    if receipt['outcome'] == 'committed':
        seen = data.get('observation') or {}
        if (seen.get('schema') != wire.OBSERVATION_SCHEMA or seen.get('ledger') != binding['ledger']
                or seen.get('target') != binding['target'] or seen.get('disposition') != 'present'
                or (seen.get('revision') != receipt['revision'] and wire.coverage(receipt) not in seen.get('covers', []))):
            _fail('操作已有回执，但当前读取尚未核实提交结果。')
    return _select(receipt, ('outcome', 'execution_id', 'revision', 'error'))


def set_voucher_note(api, month, entry_id, note, request_id):
    intent = 'mcp-note-' + request_id
    query = dict(month=month, entry_id=entry_id, intent_id=intent, **OBSERVED)
    current = api.get('/api/vouchers', **query)
    proof = _proof(current, intent, 'voucher.annotation.save')
    if proof:
        event_id = 'an-' + correction_digest(intent)
        event = next((row for row in current['annotation_history'] if row['id'] == event_id), None)
        if not event or event['after'] != note:
            _fail('同一请求编号已用于不同的备注。', 'request_id')
        return dict(entry_id=entry_id, note=current['edit_form']['note']['value'], receipt=proof)
    edit = current['edit_form']
    if not edit['available'] or not edit['note']['editable']:
        _fail('该凭证暂时不能修改备注。')
    body = dict(target=current['voucher_ref'], version=edit['version'], changes=dict(note=note))
    inspection = api.post('/api/vouchers/adjust', {**body, 'phase': 'inspect'}, receipt_schema=wire.WRITE_SCHEMA)
    if inspection['outcome'] == 'noop':
        return dict(entry_id=entry_id, note=edit['note']['value'], outcome='unchanged')
    if inspection['outcome'] != 'metadata_only' or inspection.get('receipt_scope') != current['receipt_scope']:
        _fail('该修改超出凭证备注范围。')
    txn = current['transaction']
    api.confirm('保存凭证备注', '\n'.join((f'账本 {_literal(api.book_label)}',
        f'凭证 {txn["date"]}  {_literal(entry_id)}  {_literal(txn.get("payee") or txn.get("narration", ""))}',
        f'原备注 {_literal(edit["note"]["value"])}', f'新备注 {_literal(note)}')))
    api.post('/api/vouchers/adjust', {**body, 'phase': 'save', 'plan_token': inspection['plan_token'],
                                      'idempotency_key': intent}, receipt_schema=wire.WRITE_SCHEMA,
             receipt_ledger=current['receipt_scope']['ledger'])
    result = api.get('/api/vouchers', **query)
    proof = _proof(result, intent, 'voucher.annotation.save')
    if not proof:
        _fail('尚未核实该凭证的备注回执，请用原请求编号重试。')
    return dict(entry_id=entry_id, note=result['edit_form']['note']['value'], receipt=proof)


def _entry_of(draft):
    ops = draft['operations']
    reason = draft.get('reason') or {}
    if (len(ops) != 1 or set(ops[0]) != {'type', 'operation_id', 'entry'}
            or ops[0]['type'] != 'manual_create' or draft.get('legacy_pending')
            or reason.get('code') != REASON['code'] or reason.get('text') != REASON['text']):
        _fail('该草稿不属于 MCP 日常收支。')
    entry = ops[0]['entry']
    if (not set(REQUIRED_ENTRY) <= set(entry) <= set(ENTRY_FIELDS)
            or entry['kind'] not in ('income', 'expense')):
        _fail('该草稿包含日常收支范围之外的字段。')
    return entry


def _review(draft):
    # Confirming the reason changes the backend revision; bind the reviewed business operation separately.
    return correction_digest([draft['id'], draft['operations'], draft['reason']['code'], draft['reason']['text']])


def _path(draft_id):
    if not re.fullmatch(r'cor-[0-9a-f]{32}', draft_id):
        _fail('请选择有效的日常收支草稿。', 'draft_id')
    return '/api/corrections/' + draft_id


def _load(api, draft_id):
    return api.get(_path(draft_id), **OBSERVED, intent_id='mcp-entry-execute-' + draft_id)


def _summary(detail):
    draft = detail['correction']
    entry = _entry_of(draft)
    result = dict(draft_id=draft['id'], review=_review(draft), state=draft['state'], entry=entry)
    if draft.get('error'):
        # Unexpected worker diagnostics may contain local paths. The UI owns detailed recovery.
        issue = draft['error']
        result['error'] = dict(code=issue.get('code'), field=issue.get('field'),
                               detail='日常记账任务未完成，可在 Ledger 的更正记录中核实。')
    preview = detail.get('preview')
    if preview:
        result['blockers'] = [_select(issue, ('code', 'field', 'detail')) for issue in preview['blockers']]
    return result


def entry_status(api, draft_id):
    detail = _load(api, draft_id)
    result = _summary(detail)
    proof = _proof(detail, 'mcp-entry-execute-' + draft_id, 'correction.execute')
    if proof:
        result['receipt'] = proof
        if proof['outcome'] == 'committed':
            # The original receipt remains authoritative even if a later edit changed the current voucher.
            for event in detail['history']:
                if event.get('kind') == 'correction_applied' and event.get('operation_id') == detail['correction']['operations'][0]['operation_id']:
                    result['entry_id'] = event['after']['transaction']['id']
                    result['postings'] = [_select(row, ('account', 'account_name', 'units', 'unit'))
                                          for row in event['after']['postings']]
                    break
    return result


def prepare_entry(api, request_id, **entry):
    _ordinary_options(api, entry)
    new = api.post('/api/corrections', dict(idempotency_key='mcp-entry-create-' + request_id,
                   operations=[dict(type='manual_create', entry=entry)], reason={**REASON, 'confirmed': False}))
    return entry_status(api, new['correction']['id'])


def _safe_preview(detail, entry):
    preview = detail.get('preview') or {}
    effect = preview.get('accounting_effect') or {}
    period = entry['date'][:7]
    events = preview.get('operations') or []
    if (preview.get('draft_revision') != detail['correction']['revision']
            or preview.get('correction_id') != detail['correction']['id']
            or preview.get('closed_months') != [] or preview.get('affected_months') != [period]
            or effect.get('reissue_months') != [] or effect.get('financial_changed') is not True
            or effect.get('reapply_months') != [period]
            or (preview.get('retention') or {}).get('reclaim') != []
            or len(events) != 1 or events[0].get('before') is not None
            or events[0]['operation_id'] != detail['correction']['operations'][0]['operation_id']):
        _fail('预览显示其他期间、发行或额外的业务影响，请到 Ledger 复核。')
    after = events[0]['after']
    postings = after['postings']
    signed = Decimal(entry['amount']) * (1 if entry['kind'] == 'income' else -1)
    expected = {(entry['account_id'], entry['currency']): signed, (entry['category'], entry['currency']): -signed}
    if (after['transaction']['date'] != entry['date'] or len(postings) != 2
            or {(p['account'], p['unit']): Decimal(p['units']) for p in postings} != expected):
        _fail('预览分录与已确认的收支内容不一致。')
    return preview


def _wait_preview(api, draft_id, seconds=12):
    deadline = time.monotonic() + seconds
    while True:
        detail = _load(api, draft_id)
        if detail['correction']['state'] != 'previewing' or time.monotonic() >= deadline:
            return detail
        time.sleep(.2)


def confirm_entry(api, draft_id, review, refresh_preview=False):
    detail = _load(api, draft_id)
    draft = detail['correction']
    entry = _entry_of(draft)
    if _review(draft) != review:
        _fail('草稿内容已变化，请重新读取后确认。', 'review')
    if draft['state'] in ('executing', 'completed', 'recovery_required', 'cancelled') or detail.get('execution'):
        return entry_status(api, draft_id)
    if draft['state'] == 'previewing':
        detail = _wait_preview(api, draft_id)
        draft = detail['correction']
        if draft['state'] != 'ready':
            return _summary(detail)
        if _review(draft) != review:
            _fail('试算期间草稿已变化，请重新核对。')
    source_name, category_name = _ordinary_options(api, entry)
    direction = '收入' if entry['kind'] == 'income' else '支出'
    api.confirm('确认登记一笔' + direction, '\n'.join((
        f'账本 {_literal(api.book_label)}', f'{entry["date"]}  {direction} {entry["amount"]} {entry["currency"]}',
        f'资金账户 {_literal(source_name)}  {_literal(entry["account_id"])}',
        f'收支类别 {_literal(category_name)}  {_literal(entry["category"])}',
        f'对方 {_literal(entry.get("payee", ""))}', f'摘要 {_literal(entry.get("note", ""))}')))
    path = _path(draft_id)
    if not draft['reason']['confirmed']:
        updated = api.put(path, dict(revision=draft['revision'], operations=draft['operations'],
                                     reason={**REASON, 'confirmed': True}))
        draft = updated['correction']
    if _review(draft) != review:
        _fail('确认期间草稿已变化，请重新核对。')
    if draft['state'] != 'ready' or refresh_preview:
        api.post(path + '/preview', dict(revision=draft['revision'], idempotency_key='mcp-entry-preview-' + uuid4().hex))
        detail = _wait_preview(api, draft_id)
    if detail['correction']['state'] != 'ready' or not (detail.get('preview') or {}).get('can_execute'):
        return _summary(detail)
    if _review(detail['correction']) != review:
        _fail('试算期间草稿已变化，请重新确认。')
    preview = _safe_preview(detail, entry)
    api.post(path + '/execute', dict(revision=detail['correction']['revision'], preview_id=preview['preview_id'],
             preview_token=preview['preview_token'], confirmed=True, idempotency_key='mcp-entry-execute-' + draft_id),
             receipt_schema=wire.WRITE_SCHEMA, receipt_ledger=detail['receipt_scope']['ledger'])
    return entry_status(api, draft_id)


TOOLS = [
    ('ledger_find_transactions', '按日期、关键词及资金账户找流水。账户扣款可含换汇或投资本金；查询实际花了多少及大额排序请用 get_cash_breakdown。',
     _object(dict(date_from=DAY, date_to=DAY, query=_string(160), account=_string(160),
                  page=dict(type='integer', minimum=1), limit=dict(type='integer', minimum=1, maximum=50)),
             ['date_from', 'date_to']), 'read', find_transactions),
    ('ledger_entry_options', '查指定日期可用的日常收支账户、分类和币种。准备收支时使用返回的完整 account 值。',
     _object(dict(date=DAY, kind=KIND, account_id=_string(160), currency=_string(16), query=_string(160),
                  offset=dict(type='integer', minimum=0), limit=dict(type='integer', minimum=1, maximum=50)),
             ['date', 'kind']), 'read', entry_options),
    ('ledger_set_voucher_note', '在本机确认后更新当前凭证备注。断线后用原请求编号、凭证及相同备注重试。',
     _object(dict(month=MONTH, entry_id=_string(180), note=dict(type='string', maxLength=500), request_id=REQUEST),
             ['month', 'entry_id', 'note', 'request_id']), 'daily', set_voucher_note),
    ('ledger_prepare_entry', '准备一笔开放期间的收入或支出草稿。对同一笔重试必须沿用原 request_id。',
     _object(dict(request_id=REQUEST, **ENTRY_FIELDS), ['request_id', *REQUIRED_ENTRY]), 'daily', prepare_entry),
    ('ledger_confirm_entry', '通过本机人工确认，将已准备的单笔日常收支登记入账。按原草稿重试；预览过期时可重新试算。',
     _object(dict(draft_id=DRAFT, review=REVIEW, refresh_preview=dict(type='boolean')), ['draft_id', 'review']),
     'daily', confirm_entry),
    ('ledger_entry_status', '查询日常收支草稿、已受理执行或最终提交回执。断线重启后仍可按原草稿查询。',
     _object(dict(draft_id=DRAFT), ['draft_id']), 'read', entry_status),
]
