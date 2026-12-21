"""Bounded, read-only provider checks. Results contain no provider payloads."""
from datetime import datetime, timedelta, timezone
import time
import warnings
import xml.etree.ElementTree as ET

import requests

from core.online_fetch import SourceError, json_request

TIMEOUT_SECONDS = 60


def result(state, code, message):
    return {"state": state, "checked_at": datetime.now(timezone.utc).isoformat(),
            "code": code, "message": message}


class _Client:
    def __init__(self, channel, deadline):
        self.channel = channel
        self.phase = "验证只读权限"
        self.deadline = deadline
        self.session = requests.Session()

    def _request(self, method, url, **kwargs):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise SourceError(self.channel, self.phase, "deadline")
        connect, read = kwargs["timeout"]
        kwargs["timeout"] = (min(connect, remaining / 2), min(read, remaining / 2))
        return getattr(self.session, method)(url, **kwargs)

    def get(self, url, **kwargs):
        return self._request("get", url, **kwargs)

    def post(self, url, **kwargs):
        return self._request("post", url, **kwargs)

    def json(self, method, url, phase, **kwargs):
        self.phase = phase
        return json_request(method, url, channel=self.channel, phase=phase, client=self,
                            deadline=self.deadline, **kwargs)

    def close(self):
        self.session.close()


def _period():
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=7)
    return start, end


def _wise(values, client):
    from importers.wise_protocol import API, default_profile
    headers = {"Authorization": "Bearer " + values["token"]}
    profiles = client.json("get", API + "/v1/profiles", "账户资料", headers=headers)
    pid = default_profile(profiles)["id"]
    balances = client.json("get", f"{API}/v4/profiles/{pid}/balances", "实时余额",
                           headers=headers, params={"types": "STANDARD"})
    if not isinstance(balances, list):
        raise SourceError("Wise", "实时余额", "protocol")
    start, end = _period()
    interval = {"since": start.isoformat() + "T00:00:00.000Z",
                "until": end.isoformat() + "T00:00:00.000Z", "size": 1}
    activities = client.json("get", f"{API}/v1/profiles/{pid}/activities", "活动读取",
                             headers=headers, params=interval)
    if not isinstance(activities, dict) or not isinstance(activities.get("activities"), list):
        raise SourceError("Wise", "活动读取", "protocol")
    balance = next((b for b in balances if isinstance(b, dict) and b.get("id")
                    and (b.get("currency") or (b.get("amount") or {}).get("currency"))), None)
    if balance is None:
        return result("failed", "wise_balance_missing", "Wise 尚无可核验的币种余额账户，请检查账户后重试。")
    currency = balance.get("currency") or balance["amount"]["currency"]
    try:
        statement = client.json(
            "get", f"{API}/v1/profiles/{pid}/balance-statements/{balance['id']}/statement.json",
            "分币种结单", headers=headers, params={"currency": currency, "type": "COMPACT",
            "intervalStart": interval["since"], "intervalEnd": interval["until"], "statementLocale": "en"})
    except SourceError as exc:
        if exc.status == 403:
            return result("limited", "wise_statement_access",
                          "Wise 默认资料的认证及基础读取通过，分币种结单权限受限；请补充本期 Wise 交易历史 CSV 后识别。")
        raise
    if not isinstance(statement, dict) or not isinstance(statement.get("transactions"), list):
        raise SourceError("Wise", "分币种结单", "protocol")
    return result("verified", "wise_read_verified", "已验证 Wise 默认资料的余额、活动及结单读取。")


def _kraken(values, client):
    from importers.kraken_protocol import API, sign
    def read(endpoint, phase, **params):
        path = "/0/private/" + endpoint
        def prepare():
            payload = {"nonce": str(time.time_ns()), **params}
            return {"data": payload, "headers": {"API-Key": values["key"],
                    "API-Sign": sign(path, payload, values["secret"])}}
        body = client.json("post", API + path, phase, prepare=prepare)
        if not isinstance(body, dict) or not isinstance(body.get("error"), list):
            raise SourceError("Kraken", phase, "protocol")
        if body["error"]:
            denied = any(str(error).startswith(("EAPI:Invalid key", "EAPI:Invalid signature",
                                                "EGeneral:Permission")) for error in body["error"])
            raise SourceError("Kraken", phase, "authorization" if denied else "incomplete")
        if not isinstance(body.get("result"), dict):
            raise SourceError("Kraken", phase, "protocol")
        return body["result"]
    read("Balance", "余额读取")
    earn = read("Earn/Allocations", "Earn 持仓读取")
    if not isinstance(earn.get("items"), list):
        raise SourceError("Kraken", "Earn 持仓读取", "protocol")
    start, end = _period()
    ledger = read("Ledgers", "有限流水读取", ofs=0,
                  start=int(datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc).timestamp()),
                  end=int(datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc).timestamp()))
    if not isinstance(ledger.get("ledger"), dict) or type(ledger.get("count")) is not int:
        raise SourceError("Kraken", "有限流水读取", "protocol")
    return result("verified", "kraken_read_verified", "已验证 Kraken 的余额、Earn 持仓及流水读取。")


def _ibkr(values, client):
    from ibflex import parser
    from importers import ibkr_transport
    from core.contracts.source_errors import SourceAccountError
    from core.domain.broker_accounts import IBKR_ACCOUNT, flex_account
    content = ibkr_transport.download(values["token"], values["queryId"], session=client,
                                     deadline=client.deadline, max_polls=3, notify=lambda message: None)
    envelope = ET.fromstring(content)
    if envelope.tag != "FlexQueryResponse" or envelope.get("type") != "AF":
        return result("failed", "ibkr_activity_xml_required", "请将 Query 配置为 Activity Flex，并选择 XML 输出。")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        report = parser.parse(content)
    if not getattr(report, "FlexStatements", None):
        return result("failed", "ibkr_report_empty", "Flex 报告中没有可用报表，请检查 Query 的账户、期间及输出范围。")
    try:

        values[IBKR_ACCOUNT] = flex_account(report.FlexStatements, expected=values.get(IBKR_ACCOUNT))
    except SourceAccountError as error:
        return result("failed", error.reason_code, str(error))
    return result("verified", "ibkr_report_verified", "已验证 IBKR 默认期间的 Activity Flex XML 报告。")


def verify(channel, values):
    client = _Client({"wise": "Wise", "kraken": "Kraken", "ibkr": "IBKR"}[channel],
                     time.monotonic() + TIMEOUT_SECONDS)
    try:
        return {"wise": _wise, "kraken": _kraken, "ibkr": _ibkr}[channel](values, client)
    except SourceError as exc:
        messages = {
            "authorization": "认证或所需只读权限未通过，请检查凭据及权限设置后重试。",
            "profile_ambiguous": "Wise 返回多份账户资料，无法确定本账本对应的资料。请核对授权范围。",
            "deadline": "验证已达到等待时限，请稍后重试。",
            "timeout": "验证连接超时，请检查网络后重试。",
            "certificate": "安全证书校验未通过，请检查系统时间和证书信任。",
        }
        return result("failed", channel + "_" + exc.reason,
                      messages.get(exc.reason, "未能完成所需只读接口验证，请检查网络及来源设置后重试。"))
    except Exception as exc:
        from importers.ibkr_transport import FetchError
        if isinstance(exc, FetchError):
            messages = {
                "1003": "Flex 报表目前不可用，请在 IBKR 门户运行同一 Query，核对默认期间及 XML 格式。",
                "1012": "Flex Token 已过期，请更新 Token 后重试。",
                "1014": "Flex Query 无效，请核对 Activity Flex Query ID。",
                "1015": "Flex Token 无效，请核对所填写的 Token。",
            }
            reasons = {
                "protocol": "券商未返回可识别的报告，请确认 Query 为 Activity Flex 并选择 XML 输出。",
                "pending": "券商仍在生成报告，本次验证已达到等待上限，请稍后重试。",
                "deadline": "IBKR 验证已达到等待时限，请稍后重试。",
            }
            return result("failed", "ibkr_" + (exc.provider_code or exc.reason),
                          messages.get(exc.provider_code, reasons.get(exc.reason,
                              "未能取得 IBKR Flex 报告，请检查只读凭据、报表设置或稍后重试。")))
        return result("failed", channel + "_verification_invalid",
                      "验证未取得完整有效的来源响应，请检查凭据及报表设置后重试。")
    finally:
        client.close()
