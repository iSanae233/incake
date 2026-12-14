""
import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

from core.journal.core import data

from core import register_view
from core.application.saved_review import review_basis
from core.contracts.archive_paths import ArchiveError, archive_dir
from core.contracts.errors import CorrectionError
from core.contracts.month_files import LEDGER_DIGEST, MAIN_DIGEST, POLICY_DIGEST, PRICES_DIGEST
from core.contracts.period import month_last_day
from core.domain import accounting_policy
from core.domain.account_vocabulary import cn_map
from core.domain.market_prices import exchange_rates
from core.domain.reporting_basis import digest_basis
from core.reporting_integrity import reporting_currencies
from core.source_effective import fingerprint as source_fingerprint


OPERATION = 'policy_restatement'
_CHANGING_POLICY_KEYS = {
    'fixed_assets': ('treatment', 'capitalize_min', 'method', 'life_months', 'residual_rate'),
    'fair_value': ('cost_method',),
    'invest': ('benchmark',),
}


def _projection_config(document):
    result = deepcopy(document)
    for group, keys in _CHANGING_POLICY_KEYS.items():
        settings = result.get(group)
        if settings is None:
            continue
        for key in keys:
            settings.pop(key, None)
        if not settings:
            result.pop(group)
    return result


def _assets_through(items, month):
    return [{**asset, 'estimates': [record for record in asset.get('estimates') or []
                                   if str(record.get('from') or '') <= month]}
            for asset in items if str(asset.get('date') or '')[:7] <= month]


def _booked_digest(root, entries, month, *, report_files, content_digest):
    day = month_last_day(month)
    close_observation = day + timedelta(days=1)
    booked = [entry for entry in entries if
              (isinstance(entry, data.Transaction) and entry.date <= day)
              or (isinstance(entry, data.Price) and entry.date <= day)
              or (isinstance(entry, data.Balance) and entry.date <= close_observation)]
    accounts = {posting.account for entry in booked if isinstance(entry, data.Transaction)
                for posting in entry.postings}
    accounts.update(entry.account for entry in booked if isinstance(entry, data.Balance))
    booked.extend(entry for entry in entries if entry.date <= day and
                  isinstance(entry, (data.Open, data.Close, data.Pad)) and entry.account in accounts)
    return content_digest(booked, root, close_observation + timedelta(days=1),
                          report_files.accounting_version(root),
                          digest_basis(report_files.presentation_facts(root), day))


def issued_baselines(root, months, *, queries, read_verified_edition, content_digest):
    ""
    archives = {}
    live = queries.load(root).entries
    files = queries.report_files
    facts = queries.correction_facts
    live_policy = _projection_config(files.policy_files.projection(root))
    live_assets = files.ledger_assets(root)
    for month in months:
        name = queries.month_reads.formal_archive(root, month)
        if not name or name != files.latest_archive(root, month):
            raise CorrectionError(f'{month} 缺少可追溯重述的最新正式归档。', 'month',
                                  'policy_restatement_archive_required', 409)
        directory = archive_dir(root, month, name)
        try:
            if directory.resolve() != directory:
                raise ArchiveError('归档版本不是账本内的原始目录。')
            manifest, raw = read_verified_edition(directory)
            statements = json.loads(raw)
            if manifest.get('month') != month or manifest.get('archive') != name:
                raise ArchiveError('归档内容与月份或版本不符。')
        except (ArchiveError, OSError, ValueError) as error:
            raise CorrectionError(f'{month} 的原发行版未通过完整性检查。', 'month',
                                  'policy_restatement_archive_invalid', 409) from error
        frozen = directory / 'inputs'
        if (review_basis(root, month) != review_basis(frozen, month)
                or facts.extraction_revision(root, month) != facts.extraction_revision(frozen, month)
                or queries.source_reads.index_fingerprint(root, month) != queries.source_reads.index_fingerprint(frozen, month)
                or source_fingerprint(root, month, source_files=facts) != source_fingerprint(frozen, month, source_files=facts)
                or facts.issued_digests(root, month) != facts.issued_digests(frozen, month)
                or live_policy != _projection_config(files.policy_files.projection(frozen))
                or _assets_through(live_assets, month) != _assets_through(files.ledger_assets(frozen), month)
                or _booked_digest(root, live, month, report_files=files, content_digest=content_digest)
                != _booked_digest(frozen, queries.load(frozen).entries, month,
                                  report_files=files, content_digest=content_digest)):
            raise CorrectionError(f'{month} 的账务或核对依据与最新正式归档不同，请先处理其他未发行更正。',
                                  'month', 'unpublished_changes', 409)
        archives[month] = dict(name=name, statements=statements)
    return archives


def _portfolio_costs(root, month, *, queries):
    document, changes = queries.report_files.policy_files.pair(root)
    as_of = month_last_day(month)
    cutoff = as_of + timedelta(days=1)
    entries = queries.load(root).entries
    currencies = reporting_currencies(entries, accounting_policy.currencies(document), cutoff)
    method = accounting_policy.cost_method(accounting_policy.effective(month, document, changes))
    groups = register_view.estimated_positions(
        entries, cn_map(entries), as_of, exchange_rates(entries, cutoff, currencies), currencies,
        accounting_policy.unit_cost(document, entries, through=as_of), method,
    )
    return method, {(group.account, item.commodity): (group.label, item)
                    for group in groups for item in group.positions if item.commodity not in currencies}


def portfolio_cost_differences(before_root, after_root, month, *, queries):
    ""
    before_method, before = _portfolio_costs(before_root, month, queries=queries)
    after_method, after = _portfolio_costs(after_root, month, queries=queries)
    rows = []
    if before.keys() != after.keys():
        raise CorrectionError(f'{month} 的持仓范围发生了政策以外的变化。', 'month',
                              'policy_restatement_scope_changed', 409)
    for account, symbol in sorted(before):
        name, old = before[account, symbol]
        _, new = after[account, symbol]
        if (old.units, old.cost_currency) != (new.units, new.cost_currency):
            raise CorrectionError(f'{month} 的持仓数量或成本币种发生了政策以外的变化。', 'month',
                                  'policy_restatement_scope_changed', 409)
        if old.lot_cost is None or new.lot_cost is None:
            raise CorrectionError(f'{month} 的{name} {symbol} 缺少可比较的批次成本依据。',
                                  'month', 'policy_portfolio_cost_unavailable', 409)
        rows.append(dict(account=account, name=name, symbol=symbol, quantity=format(old.units, 'f'),
                         currency=old.cost_currency, method_before=before_method, method_after=after_method,
                         before=format(old.lot_cost, 'f'), after=format(new.lot_cost, 'f'),
                         delta=format(new.lot_cost - old.lot_cost, 'f')))
    return rows


def statement_totals(published):
    """Use the displayed totals exactly as issued, including the original cash grouping."""
    balance = published['bs']
    cash = sum((Decimal(str(group['sub_cny'])) for group in balance['assets']
                if group['group'] == '货币资金'), Decimal(0))
    return {key: format(Decimal(str(amount)), '.2f') for key, amount in (
        ('assets', balance['a_cny']), ('liabilities', balance['l_cny']), ('equity', balance['eq_total']),
        ('net_profit', published['is']['net']), ('cash', cash),
    )}


def statement_impact(baselines, after, reviews, *, scope='portfolio_costs'):
    """Measure the difference from the emitted original to the proposed statement."""
    def totals(published):
        return {'net': published['is']['net'], 'assets': published['bs']['a_cny'],
                'liabs': published['bs']['l_cny'], 'equity': published['bs']['eq_total']}

    months = []
    for month, baseline in baselines.items():
        left, right = totals(baseline['statements']), totals(after[month])
        deltas = {key: Decimal(str(right[key])) - Decimal(str(left[key])) for key in left}
        review = reviews[month]
        row = dict(month=month, before_archive=baseline['name'], closed=True, available=True, changed=any(deltas.values()),
                   statements_unchanged=True)
        if scope == 'portfolio_costs':
            row.update(portfolio_costs=review, portfolio_cost_status='comparable' if review else 'no_applicable_positions')
        else:
            row['capitalization_review'] = review
        for key in left:
            row.update({f'{key}_before': left[key], f'{key}_after': right[key],
                        f'{key}_delta': float(deltas[key])})
        months.append(row)
    return dict(scope=scope, affected_months=list(baselines), months=months, cumulative={
        'net_delta': float(sum(Decimal(str(row['net_delta'])) for row in months)),
        **{f'{key}_delta': months[-1][f'{key}_delta'] for key in ('assets', 'liabs', 'equity')},
    })


def require_candidate_changes(candidate, before, policy_files, editions, *, input_fingerprints):
    """The candidate may change only the two policy documents and its new editions."""
    after = input_fingerprints(candidate)
    allowed = set(policy_files)
    for month in editions:
        allowed.update(f'reports/{month}/{name}' for name in
                       (LEDGER_DIGEST, MAIN_DIGEST, POLICY_DIGEST, PRICES_DIGEST,
                        f'附注-{month}.yaml', f'台账与附注_{month}.xlsx'))
        allowed.add(f'archives/{month}/.versions.json')
    archive_paths = tuple(f'archives/{month}/{version}/' for month, version in editions.items())
    if any(name not in allowed and not (name not in before and name.startswith(archive_paths))
           for name in before.keys() | after.keys() if before.get(name) != after.get(name)):
        raise CorrectionError('候选包含政策与新发行件之外的写入，未生成可执行的预览。',
                              code='policy_restatement_scope_changed', status=409)
