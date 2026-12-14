""
import os
from contextlib import nullcontext
from datetime import date, datetime, timedelta

import yaml
from core import notes, prices_refresh
from core.domain.accounting_policy import base_of, functional_currency
from core.domain.market_prices import missing_month_end_rates, quote_entries
from core.application import month_qualification as qualification, month_status
from core.application.saved_review import saved_queue as load_queue
from core.application.month_inputs import bean_check, load_for_month, require_source_stage
from core.application.month_review import write_matching_report
from core.command_checks import require_stage_period
from core.contracts.errors import CloseError, IncompleteReporting, ViewError
from core.contracts import request_memo
from core.contracts.period import month_last_day, month_seq
from core.currency_coverage import missing_market_quotes as missing_market_quotes


def notes_report_path(root, month):
    return root / "reports" / month / f"附注-{month}.yaml"


def write_notes_report(root, month, entries, *, files, say, debug):
    ""












    doc = notes.build(root, month, entries, files=files)
    path = notes_report_path(root, month)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        dict(doc, generated_at=datetime.now().isoformat(timespec="seconds")),
        allow_unicode=True, sort_keys=False, width=100)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    n = doc["summary"]["events"]
    say("报表附注已生成"
        + (f"（{n} 条事件）" if n else "（本期无附注事件，各节按「本期无」列示）"))
    debug(f"报表附注 → reports/{month}/{path.name}")
    return path


def prices_ready(root, me, entries=None, *, policy_files):
    """Existing dated quotes suffice only for the assets and money actually used."""
    day = date.fromisoformat(me)
    if entries is None:
        path = root / "prices.bean"
        if not path.exists():
            return False
        quotes = prices_refresh.parse_existing(path.read_text(encoding="utf-8"))
        return not missing_month_end_rates(quote_entries(quotes), day, policy_files.currencies(root))

    return (not _month_fiat_gaps(root, entries, day, policy_files)
            and not missing_market_quotes(root, entries, day, policy_files=policy_files, include_cost_holdings=True))


def _month_fiat_gaps(root, entries, day, policy_files):
    from core.currency_coverage import missing_fixings_through, reporting_currencies, required, valuation_currencies
    from core.matching_rules import cash_of

    configured = policy_files.currencies(root)
    cutoff = day + timedelta(days=1)
    currencies = reporting_currencies(entries, configured, cutoff)
    document = policy_files.optional_projection(root) or {}
    booked = required(entries, cash_of(root), cutoff)
    valued = valuation_currencies(entries, cutoff, currencies, document)
    needed = booked | valued
    current = (booked & set(configured)) | valued
    invalid = missing_month_end_rates(entries, day, current & set(currencies), base_of(currencies))
    historical = {ccy for ccys in missing_fixings_through(entries, configured, cutoff, document).values() for ccy in ccys}
    return invalid | historical | (needed - set(currencies))


def _complete_historical_fiat(root, month, entries, *, queries, ensure_rates, fetch_fiat, say, debug):
    from core.contracts.source_errors import SourceError
    from core.currency_coverage import CurrencyCoverageError

    say("取月末汇率…")
    try:
        added = ensure_rates(root, entries, month, fetch_fiat)
    except CurrencyCoverageError as exc:
        raise CloseError(str(exc)) from None
    except SourceError as exc:
        raise CloseError(f'正规历史汇率尚未取得：{exc.phase}。本月报表未生成；请稍后重试。', debug=str(exc)) from None
    except ValueError as exc:
        raise CloseError('正规历史汇率尚未取得，本月报表未生成；请稍后重新出报表。', debug=str(exc)) from None
    if added:
        say(f'已补齐 {len(added)} 项正规历史汇率；原有价格保持不变')
    return load_for_month(root, purpose='核对列报币种与汇率', month_reads=queries.month_reads, say=say, debug=debug)


def issue(context, *, queries, offline, fetch_fiat, fetch_market, write_registers, write_digests, render_diagnosis, diagnose, review_files, check_accounting_close, issuance_lock, archive_snapshot, clean_archives, audit_month, measure_month, require_write, ensure_rates, say, debug, supplemental_fx=False, pending_funding=None, publish_valuation=None):
    context = context.for_operation(context.month, "close")
    require_stage_period(context, queries=queries)
    with issuance_lock(context.root), request_memo.fresh():
        return _issue_locked(context, queries=queries, offline=offline, fetch_fiat=fetch_fiat, fetch_market=fetch_market,
                             write_registers=write_registers, write_digests=write_digests, render_diagnosis=render_diagnosis, diagnose=diagnose, review_files=review_files,
                             check_accounting_close=check_accounting_close, archive_snapshot=archive_snapshot,
                             clean_archives=clean_archives, audit_month=audit_month, measure_month=measure_month, require_write=require_write, ensure_rates=ensure_rates, say=say, debug=debug,
                             supplemental_fx=supplemental_fx, pending_funding=pending_funding, publish_valuation=publish_valuation)


def _issue_locked(context, *, queries, offline, fetch_fiat, fetch_market, write_registers, write_digests, render_diagnosis, diagnose, review_files, check_accounting_close, archive_snapshot, clean_archives, audit_month, measure_month, require_write, ensure_rates, say, debug, supplemental_fx=False, pending_funding=None, publish_valuation=None):
    require_stage_period(context.for_operation(context.month, "close"), queries=queries)

    root, month = context.root, context.month
    require_write(root)
    from core import month_activity
    reconciliation = qualification.require_account_review(root, month, queries=queries)
    manual = (qualification.required_accounts(reconciliation) and reconciliation.get("manual_only") is True)
    if (not queries.month_reads.month_path(root, month).is_file()
            and not (root / "ledger" / f"extracted-{month}.bean").is_file()
            and not manual and not month_activity.effective_activity(root, month, queries=queries)):
        raise CloseError("本期没有可结账的记账记录或到期摊销。")
    require_source_stage(root, month, "close", queries=queries)
    from core.balance_verification import require_confirmed
    document = load_queue(root, month)
    qualification.check_review(document, root=root, refund_files=queries.refund_files).require_confirmed()
    require_confirmed(root,month,document,find_archive=queries.month_reads.formal_archive, phase=queries.month_reads.calendar_period(month))
    posting_issue = queries.month_reads.posting_issue(root, month)
    if posting_issue:
        raise CloseError(posting_issue['detail'])
    first_issue = not queries.month_reads.has_issued(root, month)
    # Fail before fetching prices or rewriting any measurement outputs.
    price_entries = load_for_month(root, purpose="结账", month_reads=queries.month_reads, say=say, debug=debug)
    from core.community_reconciliation import require_opening
    require_opening(root, month, price_entries, policy_files=queries.report_files.policy_files)
    if document.get("n26_statement_present"):
        from core import n26_reconciliation as n26
        statement = n26.read_statement(root / "ledger" / f"extracted-{month}.bean", month)
        view = n26.statement_view(root, month, statement, price_entries, queries=queries)
        if detail := n26.issue_reason(view):
            raise CloseError(detail)
        recorded = [b for b in price_entries if isinstance(b, type(statement.closing)) and
                    b.date == statement.closing.date and b.account == statement.account and
                    b.amount == statement.closing.amount and
                    (b.meta or {}).get("n26_statement_side") == "closing" and
                    b.meta.get("n26_iban_digest") == view["iban_digest"]]
        if len(recorded) != 1:
            raise CloseError("N26 账银余额已核平，请先重新入账以保存结单期末余额断言。")
    from core.application.position_measurement import registered_gaps
    from core.domain.accounting_policy import with_measurement_bindings
    from core.domain.market_prices import unmapped_positions

    valuation_policy = queries.report_files.policy_files.optional_projection(root) or {}
    from core.domain.policy_rules import PolicyError, require_supported_currency
    try:
        require_supported_currency(valuation_policy)
    except PolicyError as error:
        raise CloseError(str(error)) from None
    restored = queries.report_files.valuation_recovery(root, month, price_entries, valuation_policy)
    price_entries = with_measurement_bindings(price_entries, restored)
    uncovered = unmapped_positions(price_entries, valuation_policy, month_last_day(month))
    if uncovered:
        raise CloseError("持仓尚未纳入计量，请在本月第三步核对：" + "、".join(symbol for _, symbol in uncovered))
    try:
        check_accounting_close(root,install_if_safe=False,month=month)
    except ValueError as exc:
        raise CloseError(str(exc)) from None
    previous = review_files.matching_report(root, month)
    if (previous.get("summary") or {}).get("ledger_invalid"):
        write_matching_report(root, month, preserved_summary=previous["summary"],
                              diagnose=diagnose, review_files=review_files, say=say, debug=debug)
    from core.currency_coverage import require_rates, CurrencyCoverageError
    policy_files = queries.report_files.policy_files
    measurement_through = max(month, month_status.last_closed_month(root, queries=queries) or month)
    # The first changed issue already measures through the last issued month.
    # A newly carried currency needs the fixings for those later months too.
    pricing_months = month_seq(month, measurement_through) if supplemental_fx else (month,)
    for pricing_month in pricing_months:
        last_day = month_last_day(pricing_month)
        cutoff = last_day + timedelta(days=1)
        custom_gaps = list(registered_gaps(root, price_entries, valuation_policy, last_day))
        if custom_gaps:
            raise CloseError('；'.join(f'{symbol}：{detail}' for symbol, detail in custom_gaps))
        if first_issue and pricing_month == month:
            blocker = qualification.close_review_blocker(root, month, queries=queries, pending_funding=pending_funding)
            if blocker:
                raise CloseError(blocker["detail"])
        missing_fiat = _month_fiat_gaps(root, price_entries, last_day, policy_files)
        missing_market = missing_market_quotes(root, price_entries, last_day, policy_files=policy_files)
        if not missing_fiat and not missing_market:
            say(f"·· {last_day} 本月所需行情已就绪，无需取价")
            debug(f"{last_day} 现有行情已满足本月取价条件")
        if missing_fiat and (not offline or supplemental_fx):
            price_entries = _complete_historical_fiat(root, pricing_month, price_entries, queries=queries,
                                                      ensure_rates=ensure_rates, fetch_fiat=fetch_fiat,
                                                      say=say, debug=debug)
            price_entries = with_measurement_bindings(price_entries, restored)
            missing_fiat = _month_fiat_gaps(root, price_entries, last_day, policy_files)
        try:
            require_rates(root, price_entries, cutoff, currencies=policy_files.currencies(root),
                          document=policy_files.optional_projection(root))
        except CurrencyCoverageError as exc:
            raise CloseError(str(exc)) from exc
        if missing_fiat:
            base = functional_currency(valuation_policy)
            pairs = "、".join(f"{currency}/{base}" for currency in sorted(missing_fiat))
            raise CloseError(f'缺少 {last_day} 月末汇率：{pairs}。本月报表未生成。')
        if missing_market:
            pairs = "、".join(f"{symbol}/{quote}" for symbol, quote in missing_market)
            if offline and not supplemental_fx:
                raise CloseError(f'本次预览缺少 {last_day} 月末行情：{pairs}。请先补齐后重新预览。')
            from core.contracts.source_errors import SourceError
            try:
                fetch_market(root, last_day.isoformat(), pairs=missing_market)
            except SourceError as exc:
                raise CloseError(f'未取得 {last_day} 月末行情：{pairs}。{exc.phase}。') from exc
            price_entries = load_for_month(root, purpose='核对月末行情', month_reads=queries.month_reads,
                                           say=say, debug=debug)
            missing_market = missing_market_quotes(root, price_entries, last_day, policy_files=policy_files)
            if missing_market:
                pairs = "、".join(f"{symbol}/{quote}" for symbol, quote in missing_market)
                raise CloseError(f'缺少 {last_day} 月末行情：{pairs}。本月报表未生成。')
    try:
        check_accounting_close(root,month=month)
    except ValueError as exc:
        raise CloseError(str(exc)) from None
    say("月末计量：折旧、公允价值、汇兑损益…")





    measure_month(root, measurement_through)
    say("审计与账本校验…")
    audit_code = audit_month(root, month)
    if audit_code:
        say("！审计未通过，正在做对账诊断…")
        try:
            render_diagnosis(diagnose(root, month))
        except Exception as exc:
            debug(f"对账诊断未完成：{exc}")
        raise CloseError(code=audit_code)
    bean_check(root, root / "main.bean", debug=debug)   # 进程内 loader（P2b），见 bean_check() 文档串
    if first_issue:
        # Recheck after measurement. No earlier snapshot authorizes a report.
        with request_memo.fresh():
            try:
                blocker = qualification.close_review_blocker(root, month, queries=queries,
                                                             pending_funding=pending_funding, strict=True)
            except (IncompleteReporting, ViewError) as exc:
                raise CloseError(str(exc)) from exc
        if blocker:
            raise CloseError(blocker["detail"])
    with publish_valuation(root, restored) if restored else nullcontext():
        arc = publish_reports(root, month, queries=queries, write_digests=write_digests,
                              write_registers=write_registers, archive_snapshot=archive_snapshot,
                              archive_review=lambda: review_files.archive(root, month, debug=debug),
                              say=say, debug=debug)
    if not offline:
        retention=clean_archives(root,[month],queries=queries)
        if retention['pending']:say('旧报表版本回收尚未完成，当前新版已保留，可稍后重试回收。')
    debug(f"·· 结账归档 → {arc.relative_to(root).as_posix()}")
    say("结账完成")
    debug(f"结账完成 → reports/{month}/")


def publish_reports(root, month, *, queries, write_digests, write_registers, archive_snapshot,
                    say, debug, archive_review=None):
    """Materialize a complete edition after the caller qualifies its booked inputs."""
    # Applies both to ordinary issuance after measurement and to explicit
    # policy-correction candidates, which enter directly at this boundary.
    qualification.require_account_review(root, month, queries=queries, publication=True)
    say("出表…")













    write_digests(root, month, queries=queries)
    # 台账与附注工作簿**继续随结账出具**：它是固定资产台账/持仓明细/
    # 口径说明/政策变更四张审计表，至今没有结构化对应件（statements.json
    # 不含它们），停掉等于让归档里少一份没有替身的证据。按需导出那条路
    # 只覆盖三大表与序时账（契约 tables 域），够不着这一份。
    write_registers(root, month)



    write_notes_report(root, month, queries.load(root).entries, files=queries.report_files, say=say, debug=debug)
    say("出表完成")
    if archive_review is not None:
        archive_review()
    # 双口径归档（P4a）：冻结本次结账的全部输入与产出。**不吞异常**——
    # 报表出了而口径没存下来的「半次结账」比结账失败更难发现，且下个月
    # 才暴露。归档失败 = 结账失败（非零退出），重跑 close 即得下一版。
    return archive_snapshot(root, month)
