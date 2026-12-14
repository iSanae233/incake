""





















from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["wise"]

import re
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import dateutil.parser
import requests
import yaml
from core.journal.core import amount, data
from core.journal.core.number import D
from importers.ingestion import Importer as BeangulpImporter

from core.secretbox import read_secret_file
from core.online_fetch import SourceError, json_request
from core import wise_funding_csv, wise_statement
from importers import BALANCE_API_SNAPSHOT, BALANCE_BASIS_META

from importers.wise_protocol import API, default_profile
from importers import wise_statement_csv, wise_statement_postings


def _json(url, phase, **kwargs):
    return json_request('get', url, channel='Wise', phase=phase, client=requests, **kwargs)


def _activity_page(url, params, headers):
    body = _json(url, '活动流水分页', params=params, headers=headers)
    if (not isinstance(body, dict) or not isinstance(body.get('activities'), list)
            or not all(isinstance(row, dict) for row in body['activities'])):
        raise SourceError('Wise', '活动流水分页', 'protocol')
    return body


def _next_page(body, params, seen):
    cursor = body.get('cursor')
    if cursor is None or cursor == '':
        return False
    if not isinstance(cursor, str) or cursor in seen or len(seen) >= 1000:
        raise SourceError('Wise', '活动流水分页')
    seen.add(cursor)
    params['nextCursor'] = cursor
    return True
TAG_RE = re.compile(r"<[^>]+>")
AMOUNT_RE = re.compile(r"^([+-]?)\s*([\d,]+(?:\.\d+)?)\s+([A-Z]{3})$")

SKIP_TYPES = {"CARD_CHECK"}


def clean(s: str) -> str:
    return TAG_RE.sub("", s or "").strip()


def parse_amount(s: str):
    """返回 (Decimal 值, 币种, 是否带 + 前缀)；解析失败返回 None"""
    m = AMOUNT_RE.match(clean(s))
    if not m:
        return None
    sign, num, ccy = m.groups()
    return D(num.replace(",", "")), ccy, sign == "+"


def _money_units(number):
    """补足法币分位，保留 API 提供的更细精度，不改金额。

    activities 的整数展示不代表资金精确到无穷小。Beancount 用 units
    的小数位推断容差：整数没有容差，非终止汇率即使按完整 Decimal 计算
    （包括 @@ 总价语法，其内部仍除回单价）也可能剩下除法尾差。
    两侧至少按分位表达，由引擎的原生货币精度承接尾差，不截断汇率，
    不添加平账费用，也不改全局容差。
    """
    return number.quantize(D("0.01")) if number.as_tuple().exponent > -2 else number


def month_interval(filepath: str):
    for part in Path(filepath).parts[::-1]:
        if re.fullmatch(r"\d{4}-\d{2}", part):
            y, mo = int(part[:4]), int(part[5:7])
            start = date(y, mo, 1)
            end = date(y + 1, 1, 1) if mo == 12 else date(y, mo + 1, 1)
            return start, end
    today = date.today()
    return today - timedelta(days=90), today + timedelta(days=1)


class Importer(BeangulpImporter):
    def __init__(self, config, *, reads, collect=None) -> None:
        self.config = config
        self.collect = collect
        self.reads = reads
        self.end = None

    def identify(self, filepath: str) -> bool:
        return Path(filepath).name.endswith("transferwise.yaml") or wise_statement_csv.identifies(filepath)

    def account(self, filepath: str) -> str:
        return self.config["importers"]["wise"]["account"]

    def date(self, filepath: str):
        return self.end

    def extract(self, filepath: str, existing=None):
        cfg = self.config["importers"]["wise"]
        account = cfg["account"]
        root = self.config.get('_ledger_root')
        start, end = month_interval(filepath)
        observed_month = start.strftime("%Y-%m")
        self.end = end
        files = tuple(sorted(map(Path, self.config.get("_wise_statement_paths") or ())))
        offline = wise_statement_csv.identifies(filepath)
        if files and (not offline or Path(filepath).resolve() != files[0].resolve()):
            return []
        uploaded = wise_statement_csv.load_statements(files or ([filepath] if offline else []), start, end)
        prior = self.reads.aggregate_bytes(root, observed_month) if root is not None else None
        old_entries = wise_statement.previous_entries(prior[1] if prior else None)
        required = wise_statement.prior_currencies(old_entries, account, end)
        if offline:
            self._require_offline_coverage(uploaded, old_entries, required, account, observed_month)
            return self._posted(uploaded, [], filepath, old_entries)

        token = (yaml.safe_load(read_secret_file(filepath)) or {}).get('token')
        if not token:
            raise SourceError('Wise', '在线取数配置', 'authorization')
        headers = {"Authorization": "Bearer " + token}
        balances = None
        statements = {}

        def source_balances():
            nonlocal balances
            if balances is None:
                balances = _json(f'{API}/v4/profiles/{pid}/balances','实时余额',
                                 params={'types':'STANDARD'},headers=headers)
                if not isinstance(balances,list):raise SourceError('Wise','实时余额','protocol')
            return balances

        def statement_account(currency):
            accounts = [b for b in source_balances() if isinstance(b, dict)
                        and (b.get('currency') or (b.get('amount') or {}).get('currency')) == currency]
            if len(accounts) != 1 or not accounts[0].get('id'):
                raise SourceError('Wise', f'{observed_month} {currency} 分币种结单账户身份')
            return accounts[0]['id']

        def statement(currency, *, for_funding=False):
            if currency not in statements:
                account_id = statement_account(currency)
                start_at, end_at = wise_statement.statement_interval(start, end)
                try:
                    statements[currency] = _json(
                        f"{API}/v1/profiles/{pid}/balance-statements/{account_id}/statement.json",
                        f'{observed_month} {currency} 分币种结单', headers=headers,
                        params={'currency': currency,
                                'intervalStart': start_at.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                                'intervalEnd': end_at.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                                'type': 'COMPACT', 'statementLocale': 'en'})
                except SourceError as exc:
                    statements[currency] = exc
            result = statements[currency]
            if isinstance(result, SourceError):
                if for_funding and result.status == 403:
                    # The source-review recovery for this card asks for the
                    # transaction-history CSV, which cannot prove period balances.
                    raise SourceError('Wise', '分币种账单实际出资', result.reason, result.status)
                raise result
            return result

        profiles = _json(f"{API}/v1/profiles", '账户资料', headers=headers)
        pid = default_profile(profiles)['id']
        balances_for_scope = self.balance_entries(source_balances(), account, end, filepath)
        params = {
            "since": f"{start.isoformat()}T00:00:00.000Z",
            "until": f"{end.isoformat()}T00:00:00.000Z",
            "size": 100,
        }
        entries = []
        separately_booked_cash = []
        source_activities = []
        coverage_records = []
        wise_funding = self.reads.funding
        original_source = self.reads.originals
        saved_funding_ids={r['source_basis']['activity_id'] for r in wise_funding.load(root,observed_month)
                           if r['source_basis']['account']==account} if root is not None else set()
        csv_source_rows=wise_funding_csv.load(root)
        csv_out_ids={r['resource_id'] for r in csv_source_rows if r['resource_type']=='CARD_TRANSACTION'
                     and r['direction']=='OUT' and r['source_fee']['amount'] is not None}
        used_funding_ids=set()
        parsed_statements = {}
        currencies = {b.get('currency') or b['amount']['currency'] for b in source_balances()}
        if datetime.now(timezone.utc).date() >= end:
            for currency in sorted(currencies | required):
                try:
                    body = statement(currency)
                except SourceError as exc:
                    if exc.reason != 'authorization' or currency in required:
                        raise
                else:
                    parsed_statements[currency] = wise_statement.parse_api(
                        body, account_id=statement_account(currency), currency=currency, start=start, end=end)
        authoritative = any(row.kind for stmt in parsed_statements.values() for row in stmt.rows)
        references = {row.group for stmt in parsed_statements.values() for row in stmt.rows}
        activities = []
        seen_cursors = set()
        while True:
            body = _activity_page(f"{API}/v1/profiles/{pid}/activities", params, headers)

            for a in body.get("activities", []):
                activities.append(a)
                if authoritative and self._covered_activity(a, parsed_statements, references, observed_month):
                    used_funding_ids.add(str(a.get("id")))
                    continue
                if a.get("status") != "COMPLETED" or a.get("type") in SKIP_TYPES:
                    continue
                atype = a.get("type", "")
                desc = clean(a.get("description"))
                payee = clean(a.get("title")) or None
                primary = parse_amount(a.get("primaryAmount") or "")
                secondary = parse_amount(a.get("secondaryAmount") or "")
                tx_date = dateutil.parser.parse(a["createdOn"]).date()
                source = original_source.source_activity(a,account,observed_month,primary,secondary,clean)
                if atype=='CARD_PAYMENT' and a.get('secondaryAmount') and secondary is None:
                    source = None  # merchant money is not the unresolved cash debit
                if source is not None:
                    source_activities.append(source)

                meta = data.new_metadata(filepath, 0)
                meta["payment_method"] = "Wise"
                meta["time"] = a.get("createdOn", "")[11:19]
                if source is not None:
                    meta["wise_activity_id"] = source["activity_id"]
                    meta["wise_resource_id"] = source["resource_id"]
                tags = set()

                # 余额间换汇：同一账户两条腿（-源币种 +目标币种 @ 汇率）
                if atype == "INTERBALANCE":
                    if primary and secondary:
                        rate = amount.Amount(secondary[0] / primary[0], secondary[1])
                        entries.append(
                            data.Transaction(
                                meta=meta, date=tx_date, flag="*", payee=payee,
                                narration=f"换汇 {desc}", tags=tags,
                                links=data.EMPTY_SET,
                                postings=[
                                    data.Posting(
                                        account,
                                        amount.Amount(-_money_units(secondary[0]), secondary[1]),
                                        None, None, None, None,
                                    ),
                                    data.Posting(
                                        account,
                                        amount.Amount(_money_units(primary[0]), primary[1]),
                                        None, rate, None, None,
                                    ),
                                ],
                            )
                        )
                    else:
                        raise SourceError('Wise', '换汇资金明细')
                    continue


                if (atype == 'CARD_PAYMENT' and a.get('secondaryAmount') and secondary is None
                        and primary and primary[2]):
                    raise SourceError('Wise', '退款分币种实际到账明细')

                # Exact source evidence supplies each debit and its included fee.
                if (
                    atype == "CARD_PAYMENT"
                    and not ((primary and primary[2]) or (secondary and secondary[2]))
                    and ((a.get("secondaryAmount") and secondary is None) or str(a.get('id')) in saved_funding_ids
                         or str((a.get('resource') or {}).get('id')) in csv_out_ids)
                ):
                    original = wise_funding.basis(a,account,primary,secondary,clean,csv_rows=csv_source_rows)
                    meta['wise_activity_id']=original['activity_id']
                    meta['wise_resource_id']=original['resource_id']
                    funding = wise_funding.resolve(root, original,
                        lambda currency: statement(currency, for_funding=True), csv_rows=csv_source_rows)
                    used_funding_ids.add(original['activity_id'])
                    if wise_funding.already_booked(root,original,funding):
                        separately_booked_cash.extend(
                            (tx_date, component['currency'], -D(component['total_debited']))
                            for component in funding['funding'])
                        print('[wise] 同一活动已由具有明确来源身份的人工分录完整覆盖，不重复生成',file=sys.stderr)
                        continue
                    if funding['provenance'].get('kind')=='user_confirmed':
                        print('[wise] 在线出资明细未能读取，本笔使用与原活动身份一致的已确认来源补充',file=sys.stderr)
                    from importers.rules import classify
                    target = classify(self.config,desc,payee,'Expenses:Uncategorized',
                                      month=tx_date.strftime('%Y-%m'),direction='out')
                    prior=wise_funding.confirmed_category(root,original)
                    if prior is not None:target=prior
                    if not target.startswith('Expenses:'):
                        raise SourceError('Wise','付款资金性质尚不能安全处理')
                    if target=='Expenses:Uncategorized':
                        tags.add('confirmation-needed')
                    fee_account = cfg.get('fee_account','Expenses:Invest:Fees')
                    if fee_account==target:raise SourceError('Wise','消费与手续费类别')
                    postings=[]
                    for component in funding['funding']:
                        ccy=component['currency']
                        debit=D(component['total_debited'])
                        if len(funding['funding'])==1 and (secondary or primary):
                            actual=secondary or primary
                            if actual[1]!=ccy or actual[0]!=debit:
                                raise SourceError('Wise','CSV 与 API 实扣金额不一致')
                            debit=actual[0]  # preserve the existing cash identity's Decimal representation
                        postings.append(data.Posting(account,amount.Amount(-debit,ccy),None,None,None,None))
                    if wise_funding.preserve_linked_original(root,original,funding):
                        # Preserve the user's already-linked accounting basis;
                        # all required API and CSV facts were still checked.
                        entries.append(data.Transaction(meta,tx_date,'*',payee,desc or atype,tags,data.EMPTY_SET,
                            [postings[0],data.Posting(target,None,None,None,None,None)]))
                        continue
                    for component in funding['funding']:
                        ccy=component['currency']
                        if D(component['purchase_component']):
                            postings.append(data.Posting(target,amount.Amount(D(component['purchase_component']),ccy),None,None,None,None))
                        if D(component['included_fee']):
                            postings.append(data.Posting(fee_account,amount.Amount(D(component['included_fee']),ccy),None,None,None,None))
                    meta.update(wise_funding.encoded_metadata(funding,account,target,fee_account))
                    entries.append(data.Transaction(meta,tx_date,'*',payee,desc or atype,tags,data.EMPTY_SET,postings))
                    continue

                parsed = secondary or primary
                if parsed is None:
                    raise SourceError('Wise', '交易实际资金明细')
                if parsed[0] == 0:
                    continue
                value, ccy, _ = parsed
                has_plus = (primary and primary[2]) or (secondary and secondary[2])

                if has_plus and atype == "BALANCE_DEPOSIT":
                    other = "Income:Uncategorized"
                    tags.add("confirmation-needed")
                    meta["wise_funding_event"] = "topup"
                elif has_plus and ("REFUND" in atype or "Refund" in desc):
                    other = "Income:Uncategorized"
                    tags.add("refund")
                elif has_plus:
                    other = "Income:Uncategorized"
                    tags.add("confirmation-needed")
                elif atype == "TRANSFER":
                    other = "Expenses:TransfersOut"  # 对外转账，去向待确认
                    tags.add("confirmation-needed")
                else:
                    from importers.rules import classify

                    other = classify(
                        self.config, desc, payee, "Expenses:Uncategorized",
                        month=tx_date.strftime("%Y-%m"), direction="out",
                    )

                units = amount.Amount(value if has_plus else -value, ccy)
                entries.append(
                    data.Transaction(
                        meta=meta, date=tx_date, flag="*", payee=payee,
                        narration=desc or atype, tags=tags, links=data.EMPTY_SET,
                        postings=[
                            data.Posting(account, units, None, None, None, None),
                            data.Posting(other, None, None, None, None, None),
                        ],
                    )
                )

            if not _next_page(body, params, seen_cursors):
                break
        if saved_funding_ids-used_funding_ids:
            raise SourceError('Wise','已确认出资来源对应的活动发生变化')
        coverage_records.append(original_source.coverage(account,observed_month,observed_month,source_activities))



        report_path = (self.config["_wise_report_path"] if "_wise_report_path" in self.config
                       else os.environ.get(original_source.REPORT_ENV))
        root = self.config.get("_ledger_root")
        if (report_path or self.collect is not None) and root is not None:
            needed = {row["cash"]["currency"] for row in source_activities
                      if D(row["cash"]["amount"]) > 0}
            for previous in original_source.history_months(root,account,observed_month,needed):
                y, m = map(int,previous.split("-"))
                until = date(y+(m==12),m%12+1,1)
                query = {"since":f"{previous}-01T00:00:00.000Z",
                         "until":f"{until.isoformat()}T00:00:00.000Z","size":100}
                history_cursors = set()
                while True:
                    body = _activity_page(f"{API}/v1/profiles/{pid}/activities", query, headers)
                    for activity in body.get("activities",[]):
                        if activity.get("status")!="COMPLETED" or activity.get("type") in SKIP_TYPES:
                            continue
                        fact=original_source.source_activity(activity,account,observed_month,
                            parse_amount(activity.get("primaryAmount") or ""),
                            parse_amount(activity.get("secondaryAmount") or ""),clean)
                        if fact is not None:
                            source_activities.append(fact)
                    if not _next_page(body, query, history_cursors):
                        break
                coverage_records.append(original_source.coverage(account,previous,observed_month,source_activities))

        n_txn = len(entries)
        bals = balances_for_scope
        if authoritative:
            self._check_missing_statements(currencies - parsed_statements.keys(), observed_month)
            entries += self._posted(parsed_statements, activities, filepath, old_entries)
            bals = [b for b in bals if b.amount.currency not in parsed_statements]
            n_txn = len(entries) - sum(isinstance(entry, data.Balance) for entry in entries)
        elif datetime.now(timezone.utc).date() >= end:
            activity_cash = defaultdict(Counter)
            for day, currency, number in separately_booked_cash:
                activity_cash[currency][day, number] += 1
            for txn in entries:
                for posting in txn.postings:
                    if posting.account == account and posting.units is not None and posting.units.number:
                        activity_cash[posting.units.currency][txn.date, posting.units.number] += 1
            verified = {}
            statement_currencies = set()
            unavailable = set(activity_cash) - currencies
            for currency in sorted(currencies | required):
                try:
                    body = statement(currency)
                except SourceError as exc:
                    if exc.reason != 'authorization' or currency in required:
                        raise
                    unavailable.add(currency)
                    continue
                # Empty, never-used currencies do not create a new ledger position.
                proof = wise_statement.verified_balance(
                    body, account_id=statement_account(currency), currency=currency, start=start, end=end,
                    activity_cash=activity_cash[currency], account=account, filepath=filepath)
                statement_currencies.add(currency)
                if proof.amount.number or activity_cash[currency] or currency in required:
                    verified[currency] = proof
            if unavailable:
                print(f"[wise] {observed_month} 无可用期间结单，以下币种未核对期末："
                      f"{'、'.join(sorted(unavailable))}", file=sys.stderr)
            if statement_currencies:
                print(f"[wise] {observed_month} 已与期间结单逐币种核对："
                      f"{'、'.join(sorted(statement_currencies))}", file=sys.stderr)
            bals = [b for b in bals if b.amount.currency not in statement_currencies] + list(verified.values())
        entries += bals
        print(f"[wise] 流水 {n_txn} 条，断言 {len(bals)} 条", file=sys.stderr)

        evidence = {"version": 1, "activities": source_activities, "coverage": coverage_records}
        if self.collect is not None:
            self.collect(evidence)
        if report_path:
            Path(report_path).write_text(json.dumps(evidence, ensure_ascii=False), encoding="utf-8")
        return entries

    def _posted(self, statements, activities, filepath, prior):
        entries = wise_statement_postings.project(
            statements, activities, config=self.config, filepath=filepath, reads=self.reads,
            parse_amount=parse_amount, clean=clean, previous=prior)
        account = self.account(filepath)
        entries.extend(stmt.balance(account, filepath) for stmt in statements.values() if stmt.rows or stmt.closing)
        print(f"[wise] 以期间结单实际过账为准：{'、'.join(sorted(statements))}", file=sys.stderr)
        return entries

    @staticmethod
    def _check_missing_statements(missing, month):
        if missing:
            print(f"[wise] {month} 以下币种无可用期间结单，未核对期末：{'、'.join(sorted(missing))}", file=sys.stderr)

    @staticmethod
    def _require_offline_coverage(statements, previous, required, account, month):
        currencies = required | {p.units.currency for t in previous if isinstance(t, data.Transaction)
                                 and (t.meta or {}).get("payment_method") == "Wise" for p in t.postings
                                 if p.account == account and getattr(p.units, "currency", None)}
        missing = currencies - statements.keys()
        if missing or not statements:
            phase = f"{month} 缺少 Wise 期间结单"
            raise SourceError("Wise", f"{phase}：{'、'.join(sorted(missing))}" if missing else phase)

    @staticmethod
    def _covered_activity(activity, statements, references, month):
        ref = wise_statement_postings.activity_reference(activity)
        if activity.get("type") in SKIP_TYPES:
            return False
        primary = parse_amount(activity.get("primaryAmount") or "")
        raw_secondary = clean(activity.get("secondaryAmount") or "")
        secondary = parse_amount(raw_secondary)
        if activity.get("type") == "INTERBALANCE":
            currencies = {value[1] for value in (primary, secondary) if value}
        elif secondary:
            currencies = {secondary[1]}
        elif raw_secondary:
            currencies = {token.strip() for token in raw_secondary.split(",") if re.fullmatch("[A-Z]{3}", token.strip())}
        else:
            currencies = {primary[1]} if primary else set()
        if (ref in references or activity.get("type") == "INTERBALANCE") and currencies & statements.keys():
            missing = currencies - statements.keys()
            if missing:
                raise SourceError("Wise", f"{month} {ref or '换汇'} 缺少部分资金的期间结单：{'、'.join(sorted(missing))}")
        return ref in references or bool(currencies and currencies <= statements.keys())

    # ---- 可独立测试的纯函数 ----

    def balance_entries(self, payload, acct, day, filepath):
        """v4 balances 返回 → balance 断言列表（形状对齐 kraken）。

        - **逐币种一条**：一个 Wise 账户天然多币种，断言必须按币种下；
        - **同币种合并**：STANDARD 类型下通常一币一条，但接口没承诺过唯一，
          真出现两条就相加——总额才是可断言的量；
        - **零余额跳过**：断言「这个币种是 0」没有信息量，却会在账本里凭空
          制造一个从没开过的币种头寸（与 kraken 同一处理）。
        """
        totals = {}
        for b in payload or []:
            if not isinstance(b, dict) or not isinstance(b.get('amount'), dict):
                raise SourceError('Wise', '实时余额', 'protocol')
            amt = (b or {}).get("amount") or {}
            ccy, val = amt.get("currency"), amt.get("value")
            if not ccy or val in (None, ""):
                raise SourceError('Wise', '实时余额', 'protocol')
            # 经 str 再进 Decimal：直接 D(float) 会把 IEEE754 的尾巴带进来，
            # 断言数字与对账单上印的那个数就不再逐字符相同
            number = None
            try:
                number = D(str(val))
            except (ValueError, ArithmeticError):
                pass
            if number is None or not number.is_finite():
                raise SourceError('Wise', '实时余额', 'protocol')
            totals[ccy] = totals.get(ccy, D("0")) + number
        out = []
        for ccy, n in sorted(totals.items()):
            if not n:
                continue
            meta = data.new_metadata(
                filepath, 0, {BALANCE_BASIS_META: BALANCE_API_SNAPSHOT})
            out.append(data.Balance(
                meta, day, acct, amount.Amount(n, ccy), None, None))
        return out
