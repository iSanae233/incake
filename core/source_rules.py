"""Pure source status, selection and coverage decisions over explicit inputs."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from core.contracts.source_evidence import digest, error, parser_config


def default_source_ids(rows):
    return [r['id'] for r in rows if (r['kind'] != 'online' or _wise_statements(r))
            and r['selectable'] and r['status'] in ('ready', 'stale')]


def _wise_statements(row):
    return row['channel_id'] == 'wise' and bool(row.get('files'))


def statement_summary(summary):
    ""
    def fields(record, keys):
        return {k: record[k] for k in keys if k in record and not isinstance(record[k], (dict, list))}

    dates = ('start', 'end')
    public = fields(summary, ('format_id', 'mapping_revision', 'mapping_sha256', 'reader_version',
                              'schema_version', 'currency', 'transaction_count', 'opening', 'closing',
                              'file_sha256', 'outside_month_count', 'inflow', 'outflow', 'product', 'identity_source', 'currency_source',
                              'binding_digest'))
    if summary.get('currencies'):
        public['currencies'] = [unit for unit in summary['currencies'] if isinstance(unit, str)]
        public['currency_totals'] = [fields(r, ('currency', 'transaction_count', 'inflow', 'outflow'))
                                     for r in summary['currency_totals']]
    public['declared'] = [fields(period, (*dates, 'opening', 'closing', 'row'))
                          for period in summary.get('declared', [])]
    public['gaps'] = [fields(gap, dates) for gap in summary.get('gaps', [])]
    public['observed'] = fields(summary['observed'], dates) if summary.get('observed') else None
    public['complete'] = bool(summary.get('complete') is True and public['declared'] and not public['gaps'])
    return public


def statement_coverage(summary):
    """Recover the original coverage when reading a whole-month receipt."""
    observed = summary.get('observed')
    intervals = [(date.fromisoformat(p['start']), date.fromisoformat(p['end']))
                 for p in summary['declared']]
    dates = [date.fromisoformat(observed[k]) for k in ('start', 'end')] if observed else []
    first = intervals[0][0] if intervals else min(dates, default=None)
    return coverage(intervals, dates, community_month=first.isoformat()[:7] if first else None)


def coverage(intervals, observed, *, community_month=None):
    """Observations cannot close a gap. Retain one contiguous range for older readers."""
    def span(a, b):
        return {'from': a.isoformat(), 'to': b.isoformat()}

    merged = []
    day = timedelta(days=1)
    for left, right in sorted(intervals):
        if merged and left - merged[-1][1] <= day:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    if merged:
        result = dict(kind='declared', **span(*max(merged, key=lambda pair: pair[1] - pair[0])))
    elif observed:
        result = dict(kind='observed', **span(min(observed), max(observed)))
    else:
        result = {'kind': 'unknown', 'from': None, 'to': None}
    if community_month:
        first = date.fromisoformat(community_month + '-01')
        end = first.replace(day=monthrange(first.year, first.month)[1])
        gaps, cursor = [], first
        for left, right in merged:
            if not first <= left <= right <= end:
                raise ValueError("CSV 声明期间与本月不一致。")
            if cursor < left:
                gaps.append(span(cursor, left - day))
            cursor = right + day if right < end else None
        if cursor is not None:
            gaps.append(span(cursor, end))
        result.update(intervals=[span(a, b) for a, b in merged], gaps=gaps)
    return result


def source_status(row, old, inputs, configs, versions, previous_files, old_inputs, old_manifest, attempt):
    disabled = row['disabled_reason']
    online = row['kind'] == 'online'
    if online and not inputs.get('@credential') and not _wise_statements(row) and not disabled:
        disabled = '请先在账户设置中配置在线取数。'
    community = row.get('community_csv')
    if community and not row['files'] and (old or previous_files):
        disabled = '请恢复本月绑定的 CSV 原件后重新识别。'
    selectable = not disabled and bool(inputs or old or previous_files)
    old_inputs_used = (old or {}).get('inputs', {})
    same_inputs = old_inputs_used == inputs
    connection_changed = bool(online and old and old_inputs_used.get('@credential') != inputs.get('@credential'))
    if connection_changed:
        before = {key: value for key, value in old_inputs_used.items() if key != '@credential'}
        after = {key: value for key, value in inputs.items() if key != '@credential'}
        same_inputs = before == after
    status = ('missing' if not inputs and not old else 'ready' if not old else
              'current' if same_inputs and old.get('config') == parser_config(configs)
              and all(versions.get(k) == v for k, v in old.get('versions', {}).items()) else 'stale')
    if previous_files:
        status = 'stale'
        if row['kind'] != 'online' and set(previous_files) == set(row['files']) and all(
            old_inputs.get(name) == inputs.get(name) and versions.get(cid) == old_manifest.get('versions', {}).get(cid)
            for name in previous_files if (cid := old_manifest.get('sources', {}).get(name, row['channel_id']))
        ):
            status = 'current'
    summary = saved_coverage = None
    if community:
        channel = row['channel_id']
        if (disabled or not row['files']) and not (old or previous_files):
            status, selectable = 'missing', False
        elif old:
            groups = old.get('groups', [])
            if len(groups) == 1 and groups[0].get('statement_summary'):
                try:
                    summary = statement_summary(groups[0]['statement_summary'])
                    saved_coverage = statement_coverage(summary)
                except (TypeError, KeyError, AttributeError, ValueError):
                    # A damaged saved summary must not take down unrelated sources.
                    summary = None
            if (disabled or not summary or not row.get('_statement_summary')
                    or not versions.get(channel) or channel not in old.get('versions', {})
                    or groups[0].get('channel') != channel
                    or groups[0].get('version') != old['versions'][channel]
                    or not summary.get('file_sha256') or summary['file_sha256'] != inputs.get(groups[0].get('name'))
                    or summary != statement_summary(row['_statement_summary'])):
                status = 'stale'
        elif previous_files:
            if (disabled or not versions.get(channel) or channel not in old_manifest.get('versions', {})
                    or any(old_manifest.get('sources', {}).get(name) != channel for name in previous_files)
                    or any(old_inputs.get(k) != v for k, v in inputs.items())):
                status = 'stale'
            if status == 'current' and row.get('_statement_summary'):
                summary = statement_summary(row['_statement_summary'])
    previous = None
    if old or previous_files:
        previous = {'coverage': old['coverage'] if old and not community else
                    {'from': None, 'to': None, 'kind': 'unknown'}, 'published': True}
        if summary:
            previous['statement_summary'] = summary
            previous['coverage'] = saved_coverage or statement_coverage(summary)
        if row['channel_id'] == 'n26' and old:
            for group in old.get('groups', []):
                if group.get('statement_summary'):
                    previous['n26_statement_summary'] = group['statement_summary']
        historical = (old or {}).get('declaration')
        if historical and historical.get('inputs') == digest(old['inputs']):
            previous['historical_declaration'] = {key: historical.get(key) for key in ('from', 'to', 'recorded_at')}
    known_legacy = {name for name in previous_files if name in old_inputs}
    legacy_changed = bool(row['kind'] != 'online' and known_legacy and (
        any(old_inputs[name] != inputs.get(name) for name in known_legacy)
        or set(row['files']) - set(previous_files)
    ))
    if community and previous_files and status != 'current':
        legacy_changed = True
    return dict(disabled_reason=disabled, selectable=bool(selectable), status=status,
                last_success=previous,
                last_attempt={k: attempt.get(k) for k in ('outcome', 'code', 'detail')} if attempt else None,
                recovery_action=attempt.get('recovery_action') if attempt else None,
                _inputs=inputs, _config=configs, _legacy_files=previous_files, _legacy_changed=legacy_changed,
                _connection_changed=connection_changed and status == 'current')


def block(code, detail, stages, source_id=None):
    return dict(code=code, source_id=source_id, detail=detail, stages=stages)


def stale_source(row):
    stages = ['apply', 'close'] if row.get('community_csv') else ['close']
    return block('source_stale', f"「{row['label']}」已采用的资料发生变化，请更新识别。", stages, row['id'])


def advisory(row, code, detail):
    return dict(code=code, source_id=row['id'], detail=detail)


def source_advisory(row, facts):
    if not row['required_for_close']:
        return None
    success = row['last_success']
    if not success:
        if row['files']:
            detail = '已上传，尚未识别采用。'
        elif row['kind'] == 'online':
            detail = '本月未取数，未纳入本次报表。'
        else:
            detail = '本月未提供账单，未纳入本次报表。'
        return advisory(row, 'source_not_adopted', detail)
    coverage = success['coverage']
    connection_changed = row.get('_connection_changed')
    summary = success.get('statement_summary')
    if summary and not summary['complete']:
        detail = ('账单声明的期间存在缺口，整月范围未核实。' if summary['declared'] else
                  '未声明账单期间，整月范围未核实。')
    elif coverage['kind'] == 'declared' and coverage['from'] and coverage['to'] and (
        coverage['from'] <= facts.start and coverage['to'] >= facts.end
    ):
        detail = ''
    elif coverage['kind'] == 'observed' and coverage['from'] and coverage['to']:
        detail = f"观察到 {coverage['from']} 至 {coverage['to']} 的记录，整月范围未核实。"
    elif coverage['kind'] == 'declared' and coverage['from'] and coverage['to']:
        detail = f"账单期间为 {coverage['from']} 至 {coverage['to']}，只采用已识别的资料。"
    else:
        detail = '已采用识别结果，覆盖日期未知。'
    if connection_changed:
        return advisory(row, 'source_connection_changed', detail + '保留已采用的结果，重新取数时请核对当前连接。')
    return advisory(row, 'source_coverage_unverified', detail) if detail else None


@dataclass(frozen=True)
class CompletenessInputs:
    rows: list | None
    index: dict | None
    attempts: dict
    legacy_present: bool
    aggregate_current: bool
    versions_outdated: bool
    changed_dependencies: bool
    start: str
    end: str
    ended: bool
    prepaid_due: bool = False
    manual_only: bool = False


def completeness(facts):
    blockers = list(facts.attempts.get('blockers', []))
    advisories = []
    if facts.index is None:
        if not facts.legacy_present and facts.manual_only:
            blockers.append(block('manual_month', '本月手动核对，无需自动入账。', ['apply']))
        elif not facts.legacy_present and facts.prepaid_due:
            blockers.append(block('source_extraction_required', '本期无识别结果。', ['review', 'apply']))
        elif not facts.legacy_present:
            blockers.append(block('source_extraction_required', '请先识别本期来源。', ['review', 'apply', 'close']))
    else:
        if not facts.aggregate_current:
            blockers.append(block('source_publication_incomplete', '当前识别结果与来源记录不一致，请重新识别。', ['review', 'apply', 'close']))
        elif facts.versions_outdated:
            blockers.append(block('source_versions_outdated', '已有识别使用了旧口径，请更新相关来源。', ['apply', 'close']))
        if facts.changed_dependencies:
            blockers.append(block('source_dependencies_changed', '本期采用的辅助核对依据已有变化，请重新识别。', ['apply', 'close']))
        blockers.extend(facts.index.get('blockers', []))
        if not facts.ended:
            blockers.append(block('period_not_ended', '本期尚未结束，暂不能正式定稿。', ['close']))
    for row in facts.rows or ():
        if row.get('_statement_error'):
            blockers.append(block('statement_owner', row['_statement_error'], ['apply', 'close'], row['id']))
            continue
        attempt = row.get('last_attempt') or {}
        if attempt.get('outcome') == 'failed':
            detail = attempt.get('detail') or f"「{row['label']}」上次未能完成识别。"
            stages = ['apply', 'close'] if row.get('community_csv') else ['close']
            blockers.append(block('source_attempt_failed', detail, stages, row['id']))
        elif row.get('_legacy_changed') or (facts.index is not None and row['last_success'] and row['status'] != 'current'):
            blockers.append(stale_source(row))
        elif notice := source_advisory(row, facts):
            advisories.append(notice)
    return {**{f'can_{stage}': not any(stage in issue['stages'] for issue in blockers)
               for stage in ('review', 'apply', 'close')}, 'blockers': blockers, 'advisories': advisories}


def validate_scope(rows, revision, scope):
    # A partial run must not retain an old bank bundle alongside an unverified original.
    for row in rows:
        if row.get('_statement_error'):
            raise error(row['_statement_error'], 'scope.source_ids', 400)
    if scope is None:
        # An explicit selection can withdraw an old contribution. An omitted
        # selection may only process sources that still have local evidence.
        ids = default_source_ids([row for row in rows if row.get('files')])
    else:
        if (not isinstance(scope, dict) or set(scope) != {'source_ids', 'revision'}
                or not isinstance(scope['revision'], str)):
            raise error('请选择需要识别的来源。', 'scope', 400)
        ids = scope['source_ids']
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise error('请至少选择一个来源，每个来源只选一次。', 'scope.source_ids', 400)
    available = {r['id']: r for r in rows}
    if any(i not in available for i in ids):
        raise error('所选来源不属于本期，请重新选择。', 'scope.source_ids', 400)
    if scope is not None and scope['revision'] != revision:
        raise error('来源或文件已有变化，请重新选择。', 'scope.revision')
    if any(not available[i]['selectable'] for i in ids):
        raise error('所选来源暂不能识别，请核对文件或账户设置。', 'scope.source_ids', 400)
    return dict(source_ids=ids, revision=revision)
