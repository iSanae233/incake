"""HTTP reports for one Flask application and its configured workspace queries."""
from functools import partial, wraps
import re
from datetime import date, timedelta
from pathlib import Path

from flask import abort, g, has_request_context, jsonify, request, send_from_directory

from core.application import chart_source, overview
from core.contracts.period import month_window
from core import portfolio_report
from core.contracts.archive_paths import is_archive_name
from core import entry_records as ent  # noqa: E402
from core import notes, register_view, transaction_feed
from core.application import month_status  # noqa: E402
from core import chart_semantic
from core.contracts import request_memo
from core.contracts.storage_values import ReadChangedError
from core.chart_geometry import diverging, linechart, sankey  # noqa: E402
from core.daily_view import build_sankey_data  # noqa: E402
from core.register_view import RegisterUnavailable, build_pools  # noqa: E402
from core.transaction_feed import (  # noqa: E402
    PAGE_SIZE, _to_cny, build_feed_all, classify_feed, feed_cash_cny,
)
from core.contracts.period import month_last_day
from core import statement_payloads as rj  # noqa: E402
from core.contracts.errors import CorrectionError, ViewError
from core.number_codec import num  # noqa: E402
from core import report_range as rr  # noqa: E402
from core import report_views  # noqa: E402
from core.contracts.errors import IncompleteReporting
from core.statement_payloads import (  # noqa: E402
    FIRST_MONTH,
    NoMonth,
    ccy_dict,
    cny_of,
    cutoff_of,
    months_available,
)

INVEST_MONTHS_DEFAULT = 12
INVEST_MONTHS_MAX = 60
REPORT_SUFFIXES = {".xlsx", ".yaml"}


def _bad_chart_schema(error):
    return jsonify(error='Bad Request', detail=str(error), field='chart_schema',
                   code='unsupported_chart_schema'), 400

def _observed_chart(view):
    @wraps(view)
    def read(self, *args, **kwargs):
        semantic = chart_semantic.requested(request.args)
        def calculate(physical):
            g.chart_read_root = physical
            g.chart_schema_requested = semantic
            try:
                response = view(self, *args, **kwargs)
            finally:
                g.pop('chart_schema_requested')
                g.pop('chart_read_root')
            if Path(self.data_root()).resolve() != physical:
                raise ReadChangedError('Chart workspace binding changed')
            return response

        try:
            _, response, _ = self.queries.observe_query(self.data_root(), 'semantic-chart', calculate)
        except ReadChangedError:
            return jsonify(error='Conflict', detail='账本已有变化，请刷新后再查看',
                           field='revision', code='source_changed'), 409
        return response
    return read

def _incomplete_reporting(error):
    return jsonify(error.payload()),422

def _portfolio_options(root, month, policy_files):
    pol, changes = policy_files.pair(root)
    return portfolio_report.PortfolioOptions.from_policy(pol, month, changes)

def _feed_date_range(args):
    """Validate explicit ISO dates and intersect the legacy day/month filters.

    The old filters keep their equality semantics, including an empty result
    for malformed legacy values. An empty intersection is represented by
    from > to; it does not erase any of the AND conditions.
    """
    bounds = {}
    for field in ("date_from", "date_to"):
        raw = args.get(field)
        if raw is None:
            bounds[field] = None
            continue
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
                raise ValueError
            bounds[field] = date.fromisoformat(raw)
        except ValueError:
            raise ValueError(field, "日期格式应为 YYYY-MM-DD，且必须是有效日期") from None
    lo, hi = bounds["date_from"], bounds["date_to"]
    if lo and hi and lo > hi:
        raise ValueError("date_to", "结束日期不能早于开始日期")
    ym, day = args.get("ym", ""), args.get("day", "")
    intervals = []
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", ym):
            intervals.append((date.fromisoformat(ym + "-01"), month_last_day(ym)))
    except ValueError:
        pass
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
            exact = date.fromisoformat(day)
            intervals.append((exact, exact))
    except ValueError:
        pass
    for left, right in intervals:
        lo = max(lo, left) if lo else left
        hi = min(hi, right) if hi else right
    return {"from": lo.isoformat() if lo else None,
            "to": hi.isoformat() if hi else None}

def _safe_report_name(name):
    ""





    if not name or name != name.strip():
        return False
    if any(c in name for c in "/\\:") or ".." in name or name.startswith("."):
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return False
    return Path(name).suffix.lower() in REPORT_SUFFIXES


class ReportRoutes:
    def __init__(self, queries, list_archives, resolve_root):
        self.queries = queries
        self.list_archives = list_archives
        self.resolve_root = resolve_root

    def register(self, app):
        app.register_error_handler(chart_semantic.ChartSchemaError, _bad_chart_schema)
        app.register_error_handler(IncompleteReporting, _incomplete_reporting)
        app.add_url_rule("/api/summary", view_func=self.api_summary)
        app.add_url_rule("/api/transactions", view_func=self.api_transactions)
        app.add_url_rule("/api/invest", view_func=self.api_invest)
        app.add_url_rule("/api/statements", view_func=self.api_statements)
        app.add_url_rule("/api/balances", view_func=self.api_balances)
        app.add_url_rule("/api/report-view", view_func=self.api_report_view)
        app.add_url_rule("/api/account-balances", view_func=self.api_account_balances)
        app.add_url_rule("/api/report-drill", view_func=self.api_report_drill)
        app.add_url_rule("/api/daily-view", view_func=self.api_daily_view)
        app.add_url_rule("/api/net-worth-estimates", view_func=self.api_net_worth_estimates)
        app.add_url_rule("/api/net-worth-estimates", view_func=self.api_refresh_net_worth_estimates, methods=["POST"])
        app.add_url_rule("/api/statements/range", view_func=self.api_statements_range)
        app.add_url_rule("/api/closes", view_func=self.api_closes)
        app.add_url_rule("/api/reports/<month>", view_func=self.api_report_files)
        app.add_url_rule("/api/reports/<month>/<filename>", view_func=self.api_report_download)

    def _chart_ledger(self):
        root = g.get('chart_read_root')
        if not g.get('chart_schema_requested'):
            return (*self.load_all(), None)
        loaded = self.queries.load(root)
        return loaded.entries, loaded.balance_errors, chart_source.observe(root, (loaded._proof,), queries=self.queries)

    def _money_months(self, entries):
        root = self.data_root() if has_request_context() else None
        first = self.queries.month_reads.first_reporting_month(root) if root is not None else None
        available = set(months_available(entries, root=root, initial_month=first))
        if has_request_context():
            root=self.data_root()
            available.update(m for m in self.queries.month_reads.known_months(root) if self.queries.month_reads.has_issued(root,m))
        return sorted(m for m in available if report_views.MONTH.fullmatch(m) and m<=date.today().strftime('%Y-%m'))

    def data_root(self):
        """当前请求的账本根。

        与 api_ops 蓝图同一套**会话级**解析（工作区选择在 cookie 里，
        多访客互不相见），本文件四个只读 API 自动跟随。静态资源与脚本路径
        **不**随工作区切换——那些是程序自身的文件，不是账本数据。
        """
        if has_request_context() and (bound := g.get('chart_read_root')) is not None:
            return bound
        return Path(self.resolve_root())

    def load_all(self):
        """本次请求的账本。走 core/ledger_cache：数据文件的 stat 签名没变就
        复用上次的解析结果，变了整条重建——缓存删掉只影响耗时不影响正确性。"""
        lg = self.queries.load(self.data_root())
        return lg.entries, lg.balance_errors

    def cached(self, key, factory):
        """Reuse known chart calculations within their checked source read."""
        root = g.get('chart_read_root') if has_request_context() else None
        if root is not None and not self.queries.is_persistent_projection(factory):
            return request_memo.memo('chart-model', (str(root), key), factory)
        return self.queries.derive(root if root is not None else self.data_root(), key, factory)

    def eq_tech(self):
        """本次请求这个工作区的外币折算技术科目（`fx.technical_equity`，坑 47）。

        资产负债表要按它把技术对冲科目排除在普通权益之外——与 fx_reval 同一个
        取值来源。**必须按请求现读**：工作区在 cookie 里，进程缺省是主账本的值。
        """
        return self.queries.report_files.policy_files.technical_equity(self.data_root())

    def ccys(self, entries=None, cutoff=None):
        """本次请求这个工作区的列报币种表（坑 47 同族，待办 13①）。

        与 eq_tech() 同一诊断：币种表也是按根的政策，长驻 Flask 进程里的
        模块级 `CCYS` 只是主账本启动时那一份——多账本下副本切换 currencies
        后三大表若纹丝不动，就是没走这条现读入口。**必须按请求现读**。
        """
        configured = self.queries.report_files.policy_files.currencies(self.data_root())
        if entries is not None and cutoff is not None:
            from core.currency_coverage import reporting_currencies
            return reporting_currencies(entries, configured, cutoff)
        return configured

    def rates_at(self, entries, cutoff):
        return rj.rates_at(entries, cutoff, self.cached, self.ccys(entries, cutoff))

    def is_model(self, entries, cn, start, cutoff):
        return rj.is_model(entries, cn, start, cutoff, self.cached, ccys=self.ccys(entries, cutoff),accounting_version=self.queries.report_files.accounting_version(self.data_root()))

    def daily_is_model(self, entries, cn, start, cutoff):
        return overview.daily_income(entries, cn, start, cutoff, self.cached, self.ccys(entries, cutoff))

    def build_registers(self, entries, cn, month, rates, *, cutoff=None):
        """Compatibility entry for callers bound to the current HTTP ledger."""
        return register_view.build_registers(self.data_root(), entries, cn, month, rates, cutoff=cutoff,
                                             last_closed=month_status.last_closed_month(self.data_root(), queries=self.queries),
                                             files=self.queries.report_files)

    def split_holdings(self, unit_rows, snap_rows):
        return register_view.split_holdings(unit_rows, snap_rows, self.ccys())

    def recon_status(self, entries, cn, month):
        return overview.recon_status(self.data_root(), entries, cn, month, date.today(),
                                     policy_files=self.queries.report_files.policy_files)

    def _invest_months(self, entries, n, end_month=None):
        ""










        if end_month is None:
            months_with_data = self._money_months(entries)
            end_month = months_with_data[-1] if months_with_data else f"{date.today():%Y-%m}"
        y, m = int(end_month[:4]), int(end_month[5:7])
        months = []
        for _ in range(n):
            months.append(f"{y:04d}-{m:02d}")
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        months.reverse()
        return [mk for mk in months if mk >= FIRST_MONTH]

    def _invest_payload(self, entries, cutoff, months_n, end_month=None, *, charts=None):
        currencies = self.ccys(entries, cutoff)
        policy_month = end_month or (cutoff - timedelta(days=1)).strftime("%Y-%m")
        options = _portfolio_options(self.data_root(), policy_month, self.queries.report_files.policy_files)
        months = self._invest_months(entries, months_n, end_month)
        work = {}
        if end_month:
            today = date.today()
            root = self.data_root()
            files = self.queries.report_files
            entries = files.valuation_entries(root, end_month, entries, files.statement_policy(root) or {})
            facts = self.queries.month_reads.read_files(root, end_month, today)
            available = self._money_months(entries)
            months = [month for month in months if month >= available[0]] if available else []
            work = dict(period={"m": end_month, "closed": facts.closed, "issued": facts.issued,
                                "ended": month_last_day(end_month) < today}, today=today,
                        issued_inputs=self._invest_issued_inputs(root, sorted({end_month, *months})))
        return portfolio_report.at_cutoff(
            entries, cutoff, months,
            options, currencies, self.rates_at(entries, cutoff),
            charts, **work,
        )


    def _asked_month(self, entries, arg, *, available=None):
        ""










        m = (arg or "").strip()
        if not m:
            return None
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", m):
            abort(400, f"月份格式应为 YYYY-MM，收到 {m!r}")
        if m not in (self._money_months(entries) if available is None else available):
            abort(404, f"{m} 没有可用数据——该月还没有任何交易，或月份不存在")
        return m

    @_observed_chart
    def api_summary(self):
        """实时快照。`?month=YYYY-MM` = 按该月口径看同一份快照（见 `_asked_month`）。

        带参时载荷多两个键（`requested_month` / `closed`）——不带参时**一个
        键都不多**，既有前端逐字节不受影响。
        """
        entries, balance_errors, charts = self._chart_ledger()
        root = self.data_root()
        months = self._money_months(entries)
        requested = self._asked_month(entries, request.args.get("month"), available=months)
        return jsonify(overview.snapshot(root, entries, balance_errors, months, requested, date.today(),
                                         self.ccys(), self.eq_tech(), self.queries.report_files.accounting_version(root), self.cached, charts,
                                         last_closed=month_status.last_closed_month(root, queries=self.queries),
                                         files=self.queries.report_files))

    def all_feed_rows(self, entries, cn=None, *, rates=None, first_date=None, transaction_map=None):
        root = self.data_root()
        return transaction_feed.all_feed_rows(
            root, entries, cn, rates=rates, cached=partial(self.queries.derive, root), rate_cutoff=date.today() + timedelta(days=1),
            first_date=first_date, transaction_map=transaction_map, queries=self.queries,
        )

    def api_transactions(self):
        """收支页序时流水。

        `channel_id` 与 `amt_cny` 两个字段（F-40 ①②）的**取数在这里接线、
        口径不在这里**：前者问 `core.setup.channel_by_account(root)`（建账
        登记那一份反查表），后者问 `rates_at(entries, cutoff)`——与
        `/api/summary` **同一个函数、同一条汇率链、同一个 cutoff 语义**
        （不带月份参数的实时快照 = 截至今天）。两者都不进推导缓存的行内容：
        `chan` 读的是 `config/setup.yaml`（不在 `queries.SIG_FILES`
        里，缓存下来会在改建账之后静默过期，坑 89 同族），汇率表自身则由
        `rates_at` 按 cutoff 缓存，本函数只是把它传下去。

        类别四件套（`category`/`category_cn`/`category_ambiguous`/
        `is_transfer`，F-52 ①）同理：判据在 `core/entries.category_facets()`
        ——`core/entries.view()`（三条指令的响应）用的**同一份**，这里只把
        中文名表（`queue_api.account_names`，也是 `view` 用的那一个）传下去。
        """
        try:
            date_range = _feed_date_range(request.args)
        except ValueError as exc:
            field, detail = exc.args
            return jsonify(error="Bad Request", detail=detail, field=field), 400
        entries, _ = self.load_all()
        rows = self.all_feed_rows(entries)

        kind = request.args.get("kind", "")
        account = request.args.get("account", "")
        ym = request.args.get("ym", "")
        day = request.args.get("day", "")
        q = request.args.get("q", "").strip().lower()
        months = sorted({r["ym"] for r in rows}, reverse=True)
        accounts = sorted({r["account"] for r in rows})

        if kind:
            rows = [r for r in rows if r["kind"] == kind]
        if account:
            rows = [r for r in rows if r["account"] == account]
        if ym:
            rows = [r for r in rows if r["ym"] == ym]
        if day:
            rows = [r for r in rows if r["date"] == day]
        if date_range["from"]:
            rows = [r for r in rows if r["date"] >= date_range["from"]]
        if date_range["to"]:
            rows = [r for r in rows if r["date"] <= date_range["to"]]
        if q:
            rows = [r for r in rows
                    if q in (r["who"] + r["sub"] + r["chip"]
                             + r["channel"] + r["account"]).lower()]

        page = max(int(request.args.get("page", 1)), 1)
        size = min(int(request.args.get("size", PAGE_SIZE)), 200)
        total = len(rows)
        return jsonify({"total": total, "page": page, "size": size,
                        "pages": max((total + size - 1) // size, 1),
                        "rows": rows[(page - 1) * size:page * size],
                        "facets": {"months": months, "accounts": accounts},
                        "date_range": date_range})

    def _invest_issued_inputs(self, root, months):
        selected = {}
        files = self.queries.report_files
        evidence_months = sorted(set(months) | {report_views.previous_month(month) for month in months})
        for month in evidence_months:
            archive = self.queries.month_reads.formal_archive(root, month)
            if not archive:
                continue
            try:
                frozen, payload = files.issued_source(root, month, archive)
            except report_views.ViewError as exc:
                if exc.status not in (404, 422):
                    raise
                continue
            cutoff = month_last_day(month) + timedelta(days=1)
            if payload['statements'].get('cutoff') == cutoff.isoformat():
                selected[month] = (self.queries.load(frozen).entries, files.statement_policy(frozen) or {})
        return selected

    def _invest_range_payload(self, entries, months, today, *, charts=None):
        root = self.data_root()
        currencies = self.ccys(entries, cutoff_of(months[-1], today))
        files = self.queries.report_files
        options = _portfolio_options(root, months[-1], files.policy_files)
        entries = files.valuation_entries(root, months[-1], entries, files.statement_policy(root) or {})
        periods = []
        for month in months:
            facts = self.queries.month_reads.read_files(root, month, today)
            periods.append({"m": month, "closed": facts.closed, "issued": facts.issued,
                            "ended": month_last_day(month) < today})
        return portfolio_report.in_range(entries, periods, options, currencies, today, charts,
                                         issued_inputs=self._invest_issued_inputs(root, months))


    @_observed_chart
    def api_invest(self):
        ""













        entries, _, charts = self._chart_ledger()
        today = date.today()
        chart_options = {'charts': charts} if charts else {}
        chart_key = (chart_semantic.SCHEMA, charts.policy_revision, charts.inputs) if charts else ()
        frm, to = request.args.get("from"), request.args.get("to")
        if frm or to:
            try:
                span = rr.parse_span(frm or "", to or "")
            except rr.RangeError as e:
                return jsonify(error="Bad Request", detail=str(e),
                               field=e.field), 400
            have = self._money_months(entries)
            months = [m for m in span if m in have]
            missing = [m for m in span if m not in have]
            if not months:
                abort(404, f"{span[0]} — {span[-1]} 之间没有任何有数据的月份")







            doc = dict(self.cached(("invest_range", tuple(months), today) + chart_key,
                              lambda: self._invest_range_payload(entries, months, today, **chart_options)))
            doc["requested"] = {"from": span[0], "to": span[-1]}
            doc["missing"] = missing
            if missing:
                doc["returns"] = {**doc["returns"], "twr": None}
                if "comparable" in doc["returns"]:
                    doc["returns"]["comparable"] = {**doc["returns"]["comparable"], "twr": None}
                if doc["benchmark"]:
                    doc["benchmark"] = {**doc["benchmark"], "twr": None}
            return jsonify(doc)

        try:
            months_n = int(request.args.get("months", INVEST_MONTHS_DEFAULT))
        except (TypeError, ValueError):
            months_n = INVEST_MONTHS_DEFAULT
        months_n = min(max(months_n, 1), INVEST_MONTHS_MAX)

        asked = self._asked_month(entries, request.args.get("month"))
        if asked:
            cutoff = cutoff_of(asked, today)
            doc = dict(self.cached(("invest", cutoff, months_n, asked) + chart_key,
                              lambda: self._invest_payload(entries, cutoff, months_n,
                                                      end_month=asked, **chart_options)),
                       requested_month=asked,
                       closed=self.queries.month_reads.is_closed(self.data_root(), asked, today))
            return jsonify(doc)
        cutoff = today + timedelta(days=1)
        return jsonify(self.cached(("invest", cutoff, months_n) + chart_key,
                              lambda: self._invest_payload(entries, cutoff, months_n, **chart_options)))

    def api_statements(self):
        ""












        asof = request.args.get("asof", "").strip()
        if asof:
            return self._statements_as_issued(request.args.get("month", ""), asof)

        entries, _ = self.load_all()
        root = self.data_root()
        try:
            available=self._money_months(entries)
            month=request.args.get('month') or (available[-1] if available else None)
            payload=rj.statements_payload(
                entries, month, cached=self.cached,root=root, require_reporting=True,
                initial_month=self.queries.month_reads.first_reporting_month(root),
                allow_empty=bool(month and month in available and self.queries.month_reads.is_closed(root,month)),
                ccys=self.ccys(), eq_tech=self.eq_tech(),
                accounting_version=self.queries.report_files.accounting_version(root),
                notes_of=lambda m: notes.build(root, m, entries, files=self.queries.report_files),
                # 序时账行的身份（B2①）：唯一实现在 core/entries.classify，
                # 与 `PATCH /api/entries/<entry_id>` 的定位逻辑同一份
                ids_of=lambda es: ent.classify(root, es, entry_files=self.queries.entry_files))
            return jsonify(payload)
        except NoMonth as e:
            abort(404, str(e))

    def api_balances(self):
        """通用逐科目余额（F-42）：科目层级树的**金额层数据源**。

        `GET /api/accounts/tree` 只给结构（币种不占科目层级），金额从这里按
        `account` 对上。全科目一次给完——树要展开哪一支是前端的事，让它为每个
        节点各问一次余额，就等于把「一屏数字来自 N 个口径快照」这件事重新
        发明一遍。

        `?month=YYYY-MM` 三态与 `/api/summary` **共用 `_asked_month`**（格式错
        400、不可查询 404、不给就走现行口径），载荷口径与 `/api/statements`
        同月同源（同一个 `cutoff_of` + 同一个 `rates_at`）。渲染与拼装在
        `report_json.balances_payload`，本函数只负责「取数据根 + 接缓存 +
        jsonify」——第三种余额口径就是这么长出来的，别在这里现算一个数。
        """
        entries, _ = self.load_all()
        asked = self._asked_month(entries, request.args.get("month"))
        today = date.today()
        issuance = self.queries.month_reads.issuance_status(self.data_root(), asked or today.isoformat()[:7], today)
        payload = rj.balances_payload(entries, asked, cached=self.cached, today=today, ccys=self.ccys(),
                                      require_reporting=True, issuance=issuance)
        return jsonify(payload)

    def _report_view_response(self, builder, *, reporting_rates=False):
        root = self.data_root()
        try:return jsonify(builder(root,request.args,today=date.today(),queries=self.queries))
        except CorrectionError:
            raise
        except report_views.ViewError as exc:
            return jsonify(error='Not Found' if exc.status==404 else 'Bad Request',detail=str(exc),field=exc.field,
                           **({'code':exc.code} if exc.code else {})),exc.status
        except IncompleteReporting as exc:
            if not reporting_rates:
                raise
            from scripts.api_routes import _public_demo
            from core.adapters.legacy_read_identity import root_key

            payload = exc.payload()
            if (not _public_demo() and any(use.get('fetch') for issue in exc.issues
                                          for use in issue.get('uses', ()))):
                payload['rate_scope'] = root_key(root)
            return jsonify(payload), exc.status
        except chart_semantic.ChartSchemaError:
            raise
        except (ValueError,ArithmeticError) as exc:
            return jsonify(error='Unprocessable Entity',code='invalid_reporting_basis',detail=str(exc)),422

    def api_report_view(self):
        return self._report_view_response(report_views.build_view, reporting_rates=True)

    def api_account_balances(self):
        return self._report_view_response(report_views.balance_view)

    def api_report_drill(self):
        from core import report_drill
        return self._report_view_response(report_drill.build)

    def api_net_worth_estimates(self):
        from core.application import net_worth_estimates
        from core.composition import net_worth_market
        from scripts.api_routes import _public_demo

        def calculate(root, args, *, today, queries):
            first, last = net_worth_estimates.parse_range(args.get('date_from'), args.get('date_to'), today)
            try:
                _, result, _ = queries.observe_query(root, 'net-worth-trend', lambda physical:
                    net_worth_estimates.build(physical, first, last, today, queries=queries, market=net_worth_market))
            except ReadChangedError as exc:
                raise ViewError('估值资料已有变化，请重新读取。', 'revision', 409, code='source_changed') from exc
            if _public_demo():
                result['refresh_needed'] = False
            return result

        return self._report_view_response(calculate)

    def api_refresh_net_worth_estimates(self):
        from scripts.api_routes import _guard, _public_demo
        from core.application import net_worth_estimates
        from core.adapters.net_worth_market import fetch
        from core.composition import net_worth_market

        _guard()
        if _public_demo():
            return jsonify(refreshed=False)
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body) != {'date_from', 'date_to', 'ledger'}:
            return jsonify(detail='请重新读取估值范围。'), 400
        today = date.today()
        try:
            start, end = net_worth_estimates.parse_range(body['date_from'], body['date_to'], today)
            return jsonify(net_worth_estimates.refresh(self.data_root(), start, end, today, body['ledger'],
                                                       queries=self.queries, market=net_worth_market, fetch=fetch))
        except ViewError as exc:
            return jsonify(detail=str(exc), code=exc.code, field=exc.field), exc.status

    def api_daily_view(self):
        from core import daily_summary
        return self._report_view_response(daily_summary.build)

    def api_statements_range(self):
        ""









        root = self.data_root()
        entries, _ = self.load_all()
        try:
            span = rr.parse_span(request.args.get("from", ""),
                                 request.args.get("to", ""))
        except rr.RangeError as e:
            return jsonify(error="Bad Request", detail=str(e), field=e.field), 400

        have = self._money_months(entries)
        months = [m for m in span if m in have]
        missing = [m for m in span if m not in have]
        if not months:
            abort(404, f"{span[0]} — {span[-1]} 之间没有任何可用报表的月份"
                       "（这些月还没有交易，或月份不存在）")

        for m in months:
            report_views.source(root,m,entries,queries=self.queries,defaults=True)

        today = date.today()

        def month_meta(m, _doc, src):
            return {"m": m, "closed": month_last_day(m) < today,
                    "cutoff": cutoff_of(m, today).isoformat(), **src}

        live = rr.live_payload_fn(
            entries, cached=self.cached, ccys=self.ccys(), eq_tech=self.eq_tech(),root=root,
            initial_month=self.queries.month_reads.first_reporting_month(root),
            accounting_version=self.queries.report_files.accounting_version(root),
            notes_of=lambda m: notes.build(root, m, entries, files=self.queries.report_files),
            ids_of=lambda es: ent.classify(root, es, entry_files=self.queries.entry_files))
        doc = rr.range_payload(root, months, live, month_meta, files=self.queries.report_files)
        # 请求的是 span，返回的是 span 里**有数据**的那些月——差集如实报出来，
        # 界面才能说「这几个月还没有报表」而不是默默少几列。
        doc["requested"] = {"from": span[0], "to": span[-1]}
        doc["missing"] = missing
        return jsonify(doc)

    def _statements_as_issued(self, month, asof):
        """归档口径：读 `archives/<月>/<vN>/outputs/statements.json` 原件。

        不进 ledger_cache——那是「可删掉只影响耗时」的推导缓存，而归档是事实。
        """
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            abort(404, f"按结账口径查报表要指定月份（month=YYYY-MM），收到 {month!r}")
        if not is_archive_name(asof):
            abort(404, f"归档版本号应形如 v1，收到 {asof!r}")
        root = self.data_root()
        self.queries.report_files.assert_archive_available(root, month, asof)
        arc = self.queries.report_files.archive_payload(root, month, asof)
        if arc is None:
            abort(404, f"{month} 没有 {asof} 归档——该月还没有结账到这一版")
        return jsonify(dict(arc["statements"], as_issued=True,
                            archive=arc["archive"], created_at=arc["created_at"]))

    def api_closes(self):
        """结账归档清单（双口径的口径清单）。month 省略 = 全部月份。"""
        month = request.args.get("month", "").strip()
        if month and not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            abort(404, f"月份格式应为 YYYY-MM，收到 {month!r}")
        return jsonify(self.list_archives(self.data_root(),month or None,
            request.args.get('include_reclaimed')=='true'))

    def _reports_month(self, month):
        ""




        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month or ""):
            abort(404, f"月份格式应为 YYYY-MM，收到 {month!r}")
        return self.data_root() / "reports" / month

    def api_report_files(self, month):
        """某月已出的交付件清单。

        目录不存在返回空列表而不是 404：「该月还没出过报表」是正常状态，不是
        错误——前端据此整块不渲染，不给死入口。
        """
        d = self._reports_month(month)
        files = []
        if d.is_dir():
            for p in d.iterdir():
                if not p.is_file() or not _safe_report_name(p.name):
                    continue
                st = p.stat()
                files.append({
                    "name": p.name,
                    "size": st.st_size,
                    # 出具日期在后端定型：前端零口算，时区与格式只有一处口径
                    "modified": date.fromtimestamp(st.st_mtime).isoformat(),
                })
        files.sort(key=lambda f: f["name"])
        return jsonify({"month": month, "files": files})

    def api_report_download(self, month, filename):
        """下载某月的一份交付件。"""
        d = self._reports_month(month)
        if not _safe_report_name(filename):
            abort(404, f"报表文件名不合法：{filename!r}")
        if not (d / filename).is_file():
            abort(404, f"{month} 没有这份报表文件：{filename!r}")
        return send_from_directory(d, filename, as_attachment=True)
