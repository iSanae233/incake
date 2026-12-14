"""Bounded, verified Flex downloads with errors safe for ordinary task logs.

Transport changes do not change the accounting parser's VERSION. Requests keep
the user's normal proxy discovery and TLS verification; only this local
session is used. No upstream client or global requests method is patched.
"""
import sys
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import requests
from ibflex import client
from core import online_fetch

MAX_ATTEMPTS = online_fetch.MAX_ATTEMPTS
MAX_POLLS = 5
TOTAL_SECONDS = online_fetch.TOTAL_SECONDS
CONNECT_TIMEOUT = online_fetch.CONNECT_TIMEOUT
READ_TIMEOUT = online_fetch.READ_TIMEOUT
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
REQUEST_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest"
STATEMENT_URL = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement"
PHASES = {"request": "申请账单", "download": "下载账单"}


class FetchError(RuntimeError):
    """Only static, non-sensitive facts belong to this exception."""
    def __init__(self, phase, reason, detail, status=None, provider_code=None):
        self.phase, self.reason, self.status = phase, reason, status
        self.provider_code = provider_code
        super().__init__(f"IBKR {PHASES[phase]}：{detail}；本次识别未完成，原识别结果和人工确认保留。")


def _error(phase, reason, status=None, provider_code=None):
    details = {
        "connection": "连接暂时中断，自动重试后仍未恢复，请稍后重新识别",
        "eof": "安全连接提前结束，自动重试后仍未恢复，请稍后重新识别",
        "timeout": "连接或读取超时，自动重试后仍未恢复，请稍后重新识别",
        "certificate": "安全证书验证未通过，请核对本机时间和证书信任后重新识别",
        "tls": "安全连接未能建立，请检查网络连接后重新识别",
        "deadline": "在线获取已达到等待时限，请稍后重新识别",
        "pending": "券商仍在生成账单，已达到本次等待次数，请稍后重新识别",
        "protocol": "券商返回的账单资料不完整或格式异常，请稍后重新识别",
        "authorization": "访问授权被拒绝或已过期，请核对 IBKR 在线取数设置后重新识别",
        "configuration": "券商报表配置或权限未通过，请核对 IBKR 在线取数设置后重新识别",
        "http": "券商服务暂时无法完成请求，请稍后重新识别",
        "service": "券商暂时无法提供完整账单，请稍后重新识别",
    }
    specific = {
        "1003": "这份 Flex 报表目前不可用，请在 IBKR 门户运行同一 Query，检查报表期间及输出格式",
        "1012": "Flex Token 已过期，请在 IBKR 更新 Token 后重新填写并重新识别",
        "1014": "Flex Query 无效，请核对 Activity Flex Query ID 后重新识别",
        "1015": "Flex Token 无效，请核对所填写的 Token 后重新识别",
    }
    detail = specific.get(provider_code, details[reason]) + (f"（HTTP {status}）" if status is not None else "")
    return FetchError(phase, reason, detail, status, provider_code)


def _wait(delay, deadline, clock, sleep, phase):
    online_fetch.pause(delay, deadline, clock, sleep,
                       lambda reason, status: _error(phase, reason, status))


def _get(session, url, token, query, phase, deadline, clock, sleep, notify):
    def operation(timeout, _deadline):
        response = session.get(url, params={"v": "3", "t": token, "q": query},
            headers={"user-agent": "Java"}, verify=True, allow_redirects=False,
            timeout=timeout, stream=True)
        try:
            if not 200 <= response.status_code < 300:
                raise online_fetch.HttpStatus(response.status_code)
            chunks, size = [], 0
            for chunk in response.iter_content(chunk_size=65536):
                if clock() >= deadline:
                    raise _error(phase, "deadline")
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise _error(phase, "protocol")
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            response.close()
    return online_fetch.call(operation, channel="IBKR", phase=PHASES[phase],
        deadline=deadline, clock=clock, sleep=sleep, notify=notify,
        error=lambda reason, status: _error(phase, reason, status))


def _xml(content, phase):
    root = None
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        pass
    if root is None:
        raise _error(phase, "protocol")
    return root


def _business_error(root, phase):
    # Provider ErrorMessage can echo credentials: only known codes are used.
    code = root.findtext("ErrorCode")
    reason = ("authorization" if code in ("1011", "1012", "1013", "1015") else
              "service" if code in ("1003", "1004", "1005", "1006", "1007", "1008",
                                    "1009", "1018", "1019", "1021") else "configuration")
    raise _error(phase, reason, provider_code=code if code and code.isdigit() and len(code) == 4 else None)


def _statement_url(value):
    url = value or STATEMENT_URL
    parts, port, valid = None, None, False
    try:
        parts = urlsplit(url)
        port = parts.port
        valid = True
    except ValueError:
        pass
    if not valid:
        raise _error("request", "protocol")
    hosts = {"ndcdyn.interactivebrokers.com", "gdcdyn.interactivebrokers.com"}
    if (parts.scheme != "https" or parts.hostname not in hosts or parts.username
            or parts.password or parts.query or parts.fragment or port not in (None, 443)
            or parts.path != urlsplit(STATEMENT_URL).path):
        raise _error("request", "protocol")
    # Older service replies and ibflex versions still advertise gdcdyn.
    # Validate the reply, then send credentials only to the current fixed URL.
    return STATEMENT_URL


def download(token, query_id, *, session=None, clock=time.monotonic, sleep=time.sleep, notify=None,
             deadline=None, max_polls=MAX_POLLS):
    """Return one complete original; retry only its current network operation."""
    owned = session is None
    session = requests.Session() if owned else session
    notify = notify or (lambda message: print(message, file=sys.stderr))
    deadline = clock() + TOTAL_SECONDS if deadline is None else deadline
    try:
        root = _xml(_get(session, REQUEST_URL, token, query_id, "request",
                         deadline, clock, sleep, notify), "request")
        if root.tag != "FlexStatementResponse":
            raise _error("request", "protocol")
        if root.findtext("Status") != "Success":
            _business_error(root, "request")
        reference = root.findtext("ReferenceCode")
        if not reference:
            raise _error("request", "protocol")
        url = _statement_url(root.findtext("Url"))
        for poll in range(max_polls):
            content = _get(session, url, token, reference, "download", deadline, clock, sleep, notify)
            root = _xml(content, "download")
            if root.tag == "FlexQueryResponse":
                return content
            if root.tag != "FlexStatementResponse":
                raise _error("download", "protocol")
            code = root.findtext("ErrorCode")
            if code not in (*client.SERVER_BUSY, *client.CLIENT_THROTTLED):
                _business_error(root, "download")
            if poll + 1 == max_polls:
                raise _error("download", "pending", provider_code=code)
            notify("IBKR 正在生成账单，等待后继续下载…")
            _wait(10 if code in client.CLIENT_THROTTLED else 5, deadline, clock, sleep, "download")
        raise _error("download", "pending")
    finally:
        if owned:
            session.close()
