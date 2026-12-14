"""Finite read-only HTTP operations, safe failures and shared retry policy."""
import ssl
import sys
import time

import requests

from core.contracts.source_errors import SourceError

MAX_ATTEMPTS = 3
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 30
TOTAL_SECONDS = 180
RETRY_HTTP = frozenset({429, 500, 502, 503, 504})


class HttpStatus(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(status)


def failure_kind(exc):
    pending, seen, texts, certificate, eof = [exc], set(), [], False, False
    while pending:
        value = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, (ssl.SSLCertVerificationError, ssl.CertificateError)):
            certificate = True
        if isinstance(value, ssl.SSLEOFError):
            eof = True
        if isinstance(value, BaseException):
            pending.extend(value.args)
            pending.extend(x for x in (value.__cause__, value.__context__, getattr(value, 'reason', None)) if x is not None)
        elif isinstance(value, str):
            texts.append(value.lower())
    text = ' '.join(texts)
    if certificate or any(key in text for key in (
            'certificate_verify_failed', 'certificate verify failed', 'hostname mismatch',
            'self signed certificate', 'certificate has expired', 'unable to get local issuer')):
        return 'certificate', False
    if isinstance(exc, requests.exceptions.SSLError):
        transient = eof or any(key in text for key in (
            'unexpected_eof_while_reading', 'eof occurred in violation', 'ssleoferror'))
        return ('eof', True) if transient else ('tls', False)
    if isinstance(exc, requests.exceptions.Timeout):
        return 'timeout', True
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError)):
        return 'connection', True
    return 'protocol', False


def pause(delay, deadline, clock, sleep, error):
    if clock() + delay >= deadline:
        raise error('deadline', None)
    sleep(delay)


def call(operation, *, channel, phase, deadline=None, clock=time.monotonic,
         sleep=time.sleep, notify=None, error=None):
    deadline = clock() + TOTAL_SECONDS if deadline is None else deadline
    error = error or (lambda reason, status: SourceError(channel, phase, reason, status))
    notify = notify or (lambda message: print(message, file=sys.stderr))
    for attempt in range(MAX_ATTEMPTS):
        remaining = deadline - clock()
        if remaining <= 0:
            raise error('deadline', None)
        failure, retry = None, False
        try:
            return operation((min(CONNECT_TIMEOUT, remaining/2), min(READ_TIMEOUT, remaining/2)), deadline)
        except requests.exceptions.RequestException as exc:
            reason, retry = failure_kind(exc)
            failure = error(reason, None)
        except HttpStatus as exc:
            reason = 'authorization' if exc.status in (401,403) else 'http'
            failure, retry = error(reason, exc.status), exc.status in RETRY_HTTP
        if not retry or attempt + 1 == MAX_ATTEMPTS:
            raise failure  # outside except: never retain a credential-bearing cause
        notify(f'{channel} {phase}暂未完成，正在重试（{attempt+2}/{MAX_ATTEMPTS}）…')
        pause(attempt+1, deadline, clock, sleep, error)


def json_request(method, url, *, channel, phase, client=requests, prepare=None, deadline=None, **kwargs):
    def operation(timeout, deadline):
        options = prepare() if prepare is not None else dict(kwargs)
        response = getattr(client, method)(url, **options, timeout=timeout, verify=True, allow_redirects=False)
        try:
            if not 200 <= response.status_code < 300:
                raise HttpStatus(response.status_code)
            value, valid = None, False
            try:
                value = response.json()
                valid = True
            except ValueError:
                pass
            if not valid:
                raise SourceError(channel, phase, 'protocol')
            return value
        finally:
            close = getattr(response, 'close', None)
            if close:
                close()
    return call(operation, channel=channel, phase=phase, deadline=deadline)
