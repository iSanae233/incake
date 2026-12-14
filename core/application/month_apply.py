"""Revalidate accepted source evidence and commit the seven monthly apply targets."""
from datetime import datetime, timedelta

from core.journal.parser import printer

from core.domain import investment_facts, review_decisions
from core.application.month_inputs import (derive_api_balances, extract_digest, statement_evidence,
    load_for_month, merged_extracted, require_current_extraction,
    require_source_stage, split_balances)
from core.command_checks import require_stage_period
from core.application.ports.apply_writer import MonthPosting
from core.application.ports.source_reads import SourceReads
from core.contracts.errors import ApplyCapabilityError, ApplyRecoveryError, CloseError, RollbackError
from core.contracts.period import month_last_day


def balance_lines(root, month, data, *, find_archive, phase):
    from core.periods import is_ended
    from core.balance_verification import verification
    if not is_ended(month):return []
    day = (month_last_day(month) + timedelta(days=1)).isoformat()
    lines = []
    for acct, val in sorted((data.get("balances") or {}).items()):
        if verification(root,month,data,acct,find_archive=find_archive,phase=phase)['status']!='period_end_confirmed':continue
        vals = val if isinstance(val, list) else [val]
        for v in vals:
            if not v:
                continue
            lines.append(f"{day} balance {acct}  {v}")
    return lines


def apply(context, *, posting: MonthPosting, queries, source_reads: SourceReads):
    root, month = context.root, context.month
    context = context.for_operation(month, "apply")
    require_stage_period(context, queries=queries)
    with posting.admit(context):
        require_stage_period(context, queries=queries)
        recovery = posting.open_journal()
        try:
            recovery.recover()
        except ApplyCapabilityError as exc:
            raise CloseError("当前系统无法安全保存及恢复入账，本次未写入。", debug=str(exc)) from exc
        except (ApplyRecoveryError, OSError) as exc:
            raise CloseError("上次入账未能安全恢复，请保留文件和日志并先核对。",
                             debug=str(exc)) from exc
        # Fresh input qualification belongs after any rollback and before
        # arming a rebuild from the old text marker.
        require_stage_period(context, queries=queries)
        require_current_extraction(root, month)
        require_source_stage(root, month, "apply", queries=queries)
        raw_txns, stamp, facts, native_funding = _apply_inputs(root, month, posting=posting, queries=queries)
        transaction = recovery.transaction(facts)
        writing = False
        try:
            with transaction as writer:
                writing = True
                count, unresolved = _stage_apply_locked(root, month, raw_txns, stamp, native_funding, writer, posting=posting,
                                                        queries=queries, source_reads=source_reads)
                writing = False
        except (ApplyRecoveryError, RollbackError, OSError) as exc:
            raise CloseError("本次入账未完成，请保留文件和日志并核对任务结果。",
                             debug=str(exc)) from exc
        except Exception:
            if writing:
                posting.say("本次入账未完成，已撤回本次账本和规则写入；已保存的确认保留。")
            raise
        posting.say(f"入账 {count} 笔")
        return unresolved


def _apply_inputs(root, month, *, posting, queries):
    from core.application import manual_source_links
    manual_source_links.require_resolved(root,month, queries=queries)
    extracted = root / "ledger" / f"extracted-{month}.bean"
    if not extracted.exists():
        raise CloseError("缺提取产物，请先跑 extract（识别账单）",
                         debug=f"缺 {extracted}")
    # 并账戳（F-78 ③）：这次并账消费的识别结果 / 确认 / 改判各一个内容摘要，
    # 在**读队列之前**取——并账途中有人改了队列，戳记的是改动之前，状态机
    # 照实报「确认有改动」
    qdoc = posting.read_queue()
    tr = queries.month_reads.extract_trailer(extracted)
    extract_revision = (tr or {}).get("extract") or extract_digest(extracted, read_sections=queries.month_reads.extracted_sections)
    decisions_revision = review_decisions.decisions_digest(qdoc)
    overrides_revision = review_decisions.overrides_digest(qdoc)
    reward_records, _ = queries.source_reads.investment_rewards(root, month)
    investment_revision = investment_facts.funding_posting_revision(reward_records, month)
    stamp = review_decisions.format_block_stamp(extract_revision, decisions_revision, overrides_revision,
                                               investment=investment_revision)
    facts = (("extract", extract_revision), ("decisions", decisions_revision), ("overrides", overrides_revision))
    if investment_revision:
        facts += (("investment", investment_revision),)
    raw_txns = merged_extracted(root,month,extracted,say=posting.say,policy_files=queries.report_files.policy_files, source_reads=queries.source_reads)
    from core.source_effective import effective
    raw_txns = effective(root,month,raw_txns,source_files=queries.correction_facts)
    from core.source_link_projection import mark_imported
    raw_txns = mark_imported(root,month,raw_txns,mode_of=queries.report_files.policy_files.matching_mode, source_files=queries.correction_facts)
    from core.periods import require_record_dates
    require_record_dates(root,raw_txns)
    native_funding = _require_input_currencies(root, month, raw_txns, qdoc, queries=queries)
    return raw_txns, stamp, facts, native_funding


def _require_input_currencies(root, month, txns, queue, *, queries):
    """Keep strict coverage before the journal, except for proved native cash."""
    from core.contracts import queue_identity
    from core import currency_coverage as coverage
    from core.domain import decision_rules
    from core.review_catalog import decision_catalog
    from core.source_membership import members

    policy_files = queries.report_files.policy_files
    currencies = set(policy_files.currencies(root))
    try:
        coverage.require_supported(root, txns, currencies=currencies)
        return {}
    except coverage.CurrencyCoverageError:
        pass
    native = coverage.source_funding(root, txns, queries.source_reads.read_index(root, month),
                                     currencies=currencies, policy_files=policy_files)
    choices = {item["id"]: item for item in queue.get("items", [])
               if str((item.get("decision") or {}).get("account") or "").startswith(("Assets:", "Liabilities:"))}
    rows = decision_catalog(root, month=month, doc=queue, refund_files=queries.refund_files) if choices else {}
    overrides = review_decisions.overrides(queue)
    checked = []
    for tid, txn in zip(queue_identity.txn_ids(txns), txns):
        if members(txn) in native:
            continue
        item = choices.get(tid)
        outside = coverage.monetary_currencies(txn) - currencies
        if item is not None and outside <= coverage.legal_tender(txn.date) and tid not in rows.approved_records:
            current = {**item, **decision_rules.item_of(txn)}
            if decision_rules.issue(current, rows, txn, overrides.get(tid)) is None:
                continue
        checked.append(txn)
    try:
        coverage.require_supported(root, checked, currencies=currencies)
    except coverage.CurrencyCoverageError as exc:
        raise CloseError(str(exc)) from exc
    return native


def _stage_apply_locked(root, month, raw_txns, stamp, native_funding, writer, *, posting, queries, source_reads):
    from core.application import account_booking as booking
    from core.contracts.source_errors import SourceAccountError
    from core.domain.broker_accounts import check_statement_owners, statement_owners
    from core.periods import is_ended, usable_observation

    extracted = root / "ledger" / f"extracted-{month}.bean"
    balances, prices = statement_evidence(extracted)
    owners = set(statement_owners((*raw_txns, *balances, *prices)))
    if owners:
        try:
            check_statement_owners(owners, queries.load(root).entries)
        except SourceAccountError as error:
            raise CloseError(str(error)) from None
    mf = posting.month_path()
    before = posting.read_previous_posting()
    from core import voucher_identity

    source_index = source_reads.read_index(root, month)
    previous_identity = voucher_identity.read_posted(root, month, queries=queries)
    has_new_identity = source_index is not None and source_index["version"] == 2
    if has_new_identity and writer is None:
        raise CloseError("当前平台尚不能安全写入新版凭证身份，请保留本期记录。")
    if previous_identity is not None and not has_new_identity:
        raise CloseError("缺少上次入账的来源身份依据，请恢复本期识别产物。")
    posting.restore_valuation(policy_files=queries.report_files.policy_files, writer=writer)
    for change in booking.ensure_statement_currencies(root, raw_txns, writer=writer,
                                                      policy_files=queries.report_files.policy_files):
        posting.say(f"·· 按原始流水补充账户「{change['name']}」的币种：{', '.join(change['added'])}")
    txns, unresolved = posting.apply_decisions(raw_txns, writer=writer, now=datetime.now)
    if unresolved:
        from core.contracts.month_admission import unresolved_message
        raise CloseError(unresolved_message(unresolved))
    from core.wise_statement import bind_refund_categories
    txns = bind_refund_categories(txns)


    from core import currency_coverage as coverage
    from core.source_membership import members
    targets = set()
    other_transactions = []
    reporting = set(queries.report_files.policy_files.currencies(root))
    for index, txn in enumerate(txns):
        meta = dict(txn.meta or {})
        meta.pop(coverage.NATIVE_FUNDING_META, None)
        target = meta.get("user_counter_account")
        proof = native_funding.get(members(txn))
        proved = proof is not None and coverage.native_funding_matches(txn, proof, reporting)
        if proved:
            meta[coverage.NATIVE_FUNDING_META] = ",".join(sorted(proof[0]))
        if target and any(p.account == target for p in txn.postings):
            targets.add(target)
        elif not proved:
            other_transactions.append(txn)
        if meta != txn.meta:
            txns[index] = txn._replace(meta=meta)
    try:
        coverage.require_supported(root, other_transactions, currencies=reporting)
    except coverage.CurrencyCoverageError as exc:
        raise CloseError(str(exc)) from exc
    booking.normalize_counter_accounts(root, targets, writer=writer)
    booking.ensure_prepaid_account(root, txns, writer=writer,
                                   legacy_writer=getattr(posting, 'legacy_account_writer', None))
    booking.ensure_card_authorizations(root, txns, writer=writer,
                                       legacy_writer=getattr(posting, 'legacy_account_writer', None))
    from core.application import broker_holdings
    added_positions = broker_holdings.register_first_positions(
        root, month, txns, source_index, writer=writer, policy_files=queries.report_files.policy_files)
    if added_positions:
        posting.say(f"·· 按券商原始结单登记 {len(added_positions)} 个持仓或计量明细科目")
    sections = queries.month_reads.extracted_sections(extracted, legacy_posting_names=True)
    stmt_bals, api_bals = split_balances(balances, sections)
    from core import n26_reconciliation as n26
    n26_statement = None
    if any(n26.statement_balance(b) for b in stmt_bals):
        n26_statement = n26.read_statement(extracted, month)
        stmt_bals = [b for b in stmt_bals if not n26.statement_balance(b)]
    lines = []
    rendered_txns = [printer.format_entry(txn).rstrip() for txn in txns]
    for text in rendered_txns:
        lines.extend((text, ""))
    for b in stmt_bals:
        if not usable_observation(b):continue
        lines.append(printer.format_entry(b).rstrip())
    for pr in prices:
        if not usable_observation(pr):continue
        lines.append(printer.format_entry(pr).rstrip())
    if prices:
        posting.say(f"·· 结单参考价 {len(prices)} 条随入账落盘")
    lines += balance_lines(root, month, posting.read_queue(required=True),
                           find_archive=queries.month_reads.formal_archive, phase=queries.month_reads.calendar_period(month))



    posting.write_month_block(lines, writer=writer)
    posting.say(f"准备入账 {len(txns)} 笔，正在校验…")
    # Validate every channel, including months without API-derived balances.
    from core.contracts.source_formats import BALANCE_BASIS_META, BALANCE_WISE_STATEMENT
    verified_wise = [b for b in stmt_bals
                     if (b.meta or {}).get(BALANCE_BASIS_META) == BALANCE_WISE_STATEMENT]
    validated_entries = load_for_month(root, purpose="入账", transaction=writer is not None,
                                       strict_balances=verified_wise,
                                       month_reads=queries.month_reads, say=posting.say, debug=posting.debug)
    from core.community_reconciliation import require_opening
    require_opening(root, month, validated_entries, policy_files=queries.report_files.policy_files)
    n26.guard_neighbor_transfers(root, month, txns, validated_entries, reads=source_reads)
    if n26_statement is not None:
        view = n26.statement_view(root, month, n26_statement, validated_entries, queries=queries)
        if not view["iban_confirmed"] or not view["movements_agree"] or view["cross_month_pending"]:
            raise CloseError(n26.issue_reason(view))
        if n26.ready(view) and usable_observation(n26_statement.closing):
            lines.append(printer.format_entry(n26_statement.closing).rstrip())
            posting.write_month_block(lines, writer=writer)
            validated_entries = load_for_month(root, purpose="N26 结单余额核对", transaction=writer is not None,
                    strict_balances=[*verified_wise, n26_statement.closing],
                    month_reads=queries.month_reads, say=posting.say, debug=posting.debug)
    for b in api_bals:
        posting.say(f"·· 丢弃 API 调用时刻断言 {b.account} {b.amount}"
            f"（{b.date}）——改按本期流水推导")
    derived = derive_api_balances(month, sections, entries=validated_entries,
                                  verified=verified_wise) if is_ended(month) else []
    if derived:
        lines.append("")
        lines.append("; API 渠道期末断言：期初 + 本期流水推导（非对账证据，见 basis）")
        for b in derived:
            lines.append(printer.format_entry(b).rstrip())
        posting.say(f"·· API 渠道推导断言 {len(derived)} 条")
    if has_new_identity:
        lines.append(voucher_identity.build_comment(
            mf, month, txns, rendered_txns, lines, validated_entries, source_index, previous_identity,
        ))
    elif not lines:
        # Distinguish a successfully validated empty import from an untouched
        # template. This receipt is published only together with the input stamp.
        lines.append(";; 本次识别结果没有需要写入的分录或断言。")
    posting.write_month_block(lines, stamp, writer=writer)
    posting.preserve_unchanged_mtime(before, writer=writer)
    return len(txns), unresolved
