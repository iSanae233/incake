""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from core.journal.core.data import Transaction

from core import entry_records, review_catalog
from core.application.extracted_transactions import raw_transactions
from core.application.saved_review import saved_queue
from core.contracts.archive_paths import ArchiveError, archive_dir, inputs_root
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import transaction_content
from core.contracts.period import month_last_day, month_seq
from core.domain import accounting_policy, decision_rules, durable_fx
from core.domain.account_vocabulary import cn_map
from core.period_balances import _allocation


KEY = 'fixed_assets.capitalize_min'
SCOPE = 'capitalization_threshold'


def _blocked(month, detail, *, code='threshold_evidence_unavailable', asset_id=None):
    return CorrectionError(f'{month} {detail}', 'month', code, 409, month=month,
                           **({'asset_id': asset_id} if asset_id else {}))


def _terms(record):
    if len(record['items']) == 1:
        item = record['items'][0]
        if item['key'] == KEY:
            result = accounting_policy.increased_threshold(item["before"], item["after"])
            if result is not None:
                return result
    raise _blocked(record['effective_from'], '此入口只可提高一项已有原币门槛。',
                   code='threshold_change_unsupported')


def _issue_evidence(root, month, baselines, *, queries, read_verified_edition):
    name = (baselines.get(month) or {}).get('name')
    if name is None:
        name = queries.month_reads.formal_archive(root, month)
        if not name or name != queries.report_files.latest_archive(root, month):
            raise _blocked(month, '期初资产原购置月没有可核实的正式归档。')
        path = archive_dir(root, month, name)
        try:
            if path.resolve() != path:
                raise ArchiveError('资产原发行版路径有变。')
            manifest, _ = read_verified_edition(path)
            if (manifest.get('month'), manifest.get('archive')) != (month, name):
                raise ArchiveError('原发行版的清单与所选版本不符。')
        except (ArchiveError, OSError, ValueError) as error:
            raise _blocked(month, '期初资产的原购置月归档完整性检查未通过。') from error
    return inputs_root(root, month, name)


def _purchase(item, txn, source_month, source_item, *, evidence):
    name = item['name']
    registration = item.get('source_registration')
    terms = ('id', 'date', 'cost', 'currency')
    if not isinstance(registration, dict) or any(registration.get(key) != item.get(key) for key in terms):
        raise _blocked(source_month, f'资产「{name}」缺少一致的初始登记。')
    raw, queue, catalog, original_registrations, original_postings = evidence(source_month)
    original = original_registrations.get(source_item, [])
    posted = original_postings.get(source_item, [])
    if (len(original) != 1 or original[0].get('source_registration') != registration
            or str(txn.date) != str(item['date']) or len(posted) != 1
            or transaction_content(posted[0]) != transaction_content(txn)):
        raise _blocked(source_month, f'资产「{name}」的取得日、初始登记或分录与原发行资料不符。')
    saved = [row for row in queue.get('items', ()) if row.get('id') == source_item]
    extracted = raw.get(source_item)
    if (len(saved) != 1 or (saved[0].get('decision') or {}).get('durable') is not True
            or extracted is None or extracted.date != txn.date):
        raise _blocked(source_month, f'资产「{name}」缺少单一原购置记录和固定资产确认。')
    if len(extracted.postings) != 2:
        raise _blocked(source_month, f'资产「{name}」涉及拆分付款或复合分录，需单独核实购置本金。')
    try:
        facts = decision_rules.durable_eligibility(saved[0], catalog, extracted)
        if 'principal_parts' in facts or item.get('fx_components') or registration.get('fx_components'):
            raise _blocked(source_month, f'资产「{name}」涉及多项出资本金。')
        basis = durable_fx.acquisition_cost(
            facts, saved[0]['decision'], extracted.date,
            lambda request: durable_fx.posted_observation(request, facts, registration, extracted.date),
        )
        if basis is None or basis['currency'] != registration.get('currency') or basis['cost'] != Decimal(str(registration['cost'])):
            raise _blocked(source_month, f'资产「{name}」原币购置本金与已确认原值无法勾稽。')
    except (decision_rules.DecisionError, InvalidOperation) as error:
        raise _blocked(source_month, f'资产「{name}」的历史购置或计价依据不足。') from error
    return facts, basis


def reviews(root, candidate, baselines, record, *, queries, read_verified_edition):
    ""
    currency, old, new = _terms(record)
    files = queries.report_files
    first, last = next(iter(baselines)), next(reversed(baselines))
    frozen = _issue_evidence(root, last, baselines, queries=queries, read_verified_edition=read_verified_edition)
    historical, history = files.policy_files.pair(frozen)
    candidate_policy, candidate_history = files.policy_files.pair(candidate)
    genesis = (history.get('genesis') or {}).get('month')
    if not genesis or any(accounting_policy.treatment(accounting_policy.effective(month, historical, history)) != 'capitalize'
                          for month in month_seq(genesis, last)):
        raise _blocked(first, '历史期间的资本化处理口径不一致，无法按本入口验证。')
    result = {month: dict(currency=currency, before=format(old[currency], 'f'), after=format(new[currency], 'f'),
                          opening=[], purchases=[]) for month in baselines}
    for month in baselines:
        original_root = _issue_evidence(root, month, baselines, queries=queries, read_verified_edition=read_verified_edition)
        original = accounting_policy.effective(month, *files.policy_files.pair(original_root))
        proposed = accounting_policy.effective(month, candidate_policy, candidate_history)
        if (accounting_policy.treatment(original) != 'capitalize' or accounting_policy.treatment(proposed) != 'capitalize'
                or accounting_policy.capitalize_min(original) != old or accounting_policy.capitalize_min(proposed) != new):
            raise _blocked(month, '原发行或候选的有效门槛与本次核对范围不符。')

    loaded = queries.load(frozen)
    if not loaded._proof.coverage_complete:
        raise _blocked(last, '最晚原发行版的账簿输入不完整。')
    ledger = [row for row in loaded.entries if row.date <= month_last_day(last)]
    assets = [item for item in files.ledger_assets(frozen) if str(item.get('date', ''))[:7] <= last]
    if not assets:
        raise _blocked(last, '没有已确认的同类历史购置可供验证。', code='threshold_no_comparable_purchases')
    if any(not item.get('id') or not item.get('name') or not item.get('date') for item in assets):
        raise _blocked(last, '固定资产台账缺少可核对的身份或取得日期。')
    if any(count > 1 for count in Counter(item['id'] for item in assets).values()):
        raise _blocked(last, '固定资产台账存在重复登记身份。')
    accounts = {account: kind for account, (kind, _) in cn_map(ledger).items() if kind in ('固定资产', '累计折旧')}
    accounts.setdefault(accounting_policy.cost_account(historical), '固定资产')
    for txn in ledger:
        if isinstance(txn, Transaction):
            for posting in txn.postings:
                if posting.account.startswith('Assets:FixedAssets:'):
                    accounts.setdefault(posting.account, '固定资产')
    booked = entry_records.classify(frozen, ledger, entry_files=queries.entry_files)
    by_source = defaultdict(list)
    for item in assets:
        by_source[item.get('source_month'), item.get('source_item')].append(item['id'])
    original_transactions = {}
    allocation_ledger = []
    for txn in ledger:
        identity = booked.get(id(txn), {})
        matches = by_source[identity.get('source_month'), identity.get('id')]
        if identity.get('source') == 'bill' and len(matches) == 1 and 'durable' in (txn.tags or ()):
            meta = txn.meta or {}
            existing = meta.get('durable_id') or meta.get('fa_id')
            if existing and existing != matches[0]:
                raise _blocked(str(txn.date)[:7], f'资产分录「{txn.narration}」的登记编号与来源不符。')
            linked = txn._replace(meta={**meta, 'durable_id': matches[0]})
            original_transactions[id(linked)] = txn
            allocation_ledger.append(linked)
        else:
            allocation_ledger.append(txn)
    try:
        allocated, unassigned = _allocation(frozen, allocation_ledger, accounts, assets, schedule_for=files.asset_schedule, base=accounting_policy.functional_currency(historical))
    except (InvalidOperation, KeyError, TypeError, ValueError) as error:
        raise _blocked(last, '固定资产原值或折旧无法按台账逐件核对。') from error
    extra = next(((txn, posting) for entries in unassigned.values() for txn, posting in entries
                  if posting.units and posting.units.number), None)
    if extra:
        txn, posting = extra
        raise _blocked(txn.date.isoformat()[:7], f'固定资产分录「{txn.narration or posting.account}」没有唯一台账依据。')

    seen = set()

    @lru_cache(maxsize=None)
    def evidence(month):
        source = _issue_evidence(root, month, baselines, queries=queries, read_verified_edition=read_verified_edition)
        loaded = queries.load(source)
        if not loaded._proof.coverage_complete:
            raise _blocked(month, '原取得月的冻结账簿输入不完整。')
        identities = entry_records.classify(source, loaded.entries, entry_files=queries.entry_files)
        postings = defaultdict(list)
        for txn in loaded.entries:
            identity = identities.get(id(txn), {})
            if identity.get('source_month') == month and identity.get('id'):
                postings[identity['id']].append(txn)
        queue = saved_queue(source, month)
        raws = raw_transactions(source, month, mode_of=files.policy_files.matching_mode, source_reads=queries.source_reads)
        catalog = review_catalog.decision_catalog(source, month=month, doc=queue, refund_files=queries.refund_files)
        registrations = defaultdict(list)
        for item in files.ledger_assets(source):
            if item.get('source_month') == month:
                registrations[item.get('source_item')].append(item)
        return raws, queue, catalog, registrations, postings

    for item in sorted(assets, key=lambda asset: (str(asset['date']), asset['id'])):
        month = date.fromisoformat(str(item['date'])).isoformat()[:7]
        source_month, source_item = item.get('source_month'), item.get('source_item')
        name = item['name']
        if month < genesis or source_month != month or not source_item or (month, source_item) in seen:
            raise _blocked(month, f'资产「{name}」的期初或原始购置来源无法唯一重建。')
        seen.add((month, source_item))
        costs = [(txn, posting) for account, entries in allocated[item['id']].items()
                 if accounts[account] == '固定资产' for txn, posting in entries]
        if len(costs) != 1:
            raise _blocked(month, f'资产「{name}」缺少唯一的原值分录，或出现后续原值调整。')
        txn, posting = costs[0]
        txn = original_transactions.get(id(txn), txn)
        identity = booked.get(id(txn), {})
        if ('durable' not in (txn.tags or ()) or identity.get('id') != source_item
                or identity.get('source_month') != source_month):
            raise _blocked(month, f'资产「{name}」的已入账凭证与原确认身份不符。')
        facts, basis = _purchase(item, txn, source_month, source_item, evidence=evidence)
        if (posting.cost is not None or posting.price is not None or posting.account != basis['account']
                or posting.units.currency != basis['currency'] or posting.units.number != basis['cost']):
            raise _blocked(month, f'资产「{name}」的已确认成本与原值分录无法勾稽。')
        ccy, amount = facts['original_ccy'], facts['original_amount']
        prior = accounting_policy.capitalize_min(accounting_policy.effective(month, historical, history))
        if ccy not in old or ccy not in prior or amount < prior[ccy]:
            raise _blocked(month, f'资产「{name}」的原币门槛或原确认依据无法核实。')
        target = new[ccy] if ccy == currency else prior[ccy]
        if amount < target:
            raise _blocked(month, f'资产「{name}」原购置本金 {amount:f} {ccy} 低于新门槛 {target:f}，需要重新分类。',
                           code='threshold_historical_reclassification', asset_id=item['id'])
        row = dict(asset_id=item['id'], name=name, date=str(item['date']),
                   source_month=source_month, source_item=source_item,
                   original_amount=format(amount, 'f'), original_currency=ccy,
                   cost=format(basis['cost'], 'f'), cost_currency=basis['currency'],
                   before_threshold=format(prior[ccy], 'f'), after_threshold=format(target, 'f'))
        if month < first:
            result[first]['opening'].append(row)
        elif month in result:
            result[month]['purchases'].append(row)
        else:
            raise _blocked(month, f'资产「{name}」属未纳入正式比较的历史月份。')
    if not any(row['original_currency'] == currency for period in result.values()
               for row in (*period['opening'], *period['purchases'])):
        raise _blocked(last, f'没有 {currency} 同类历史购置可供验证。', code='threshold_no_comparable_purchases')
    return result


def verify_issued(frozen, month, record, reviewed, *, queries):
    """Read the policy and review frozen with the edition actually offered."""
    files = queries.report_files.policy_files
    _, _, expected = _terms(record)
    document, history = files.pair(frozen)
    effective = accounting_policy.effective(month, document, history)
    decision = next((row for row in history['amendments'] if row.get('id') == record['id']), {})
    restatement = (decision.get('effect') or {}).get('restatement') or {}
    issued = next((row for row in restatement.get('months', []) if row.get('month') == month), {})
    if (accounting_policy.treatment(effective) != 'capitalize'
            or accounting_policy.capitalize_min(effective) != expected
            or issued.get('capitalization_review') != reviewed):
        raise _blocked(month, '正式候选没有保留已核实的固定资产门槛与逐件依据。', code='candidate_incomplete')
