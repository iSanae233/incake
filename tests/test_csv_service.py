"""No real books. Test the host boundary independently of child availability."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from core.adapters import csv_service as service, csv_facts
from incake_connectors import check, manual_csv

CSV = b"Date,Description,Amount\n2026-03-15,Example,1.25\n"
DIR = Path(check.__file__).parent / 'connectors/south-demo'


def reply(monkeypatch, value, *, wrong=False):
    def respond(payload):
        return json.dumps(dict(request="x" if wrong else sha256(payload).hexdigest(), result=value)).encode()
    monkeypatch.setattr(service, '_exchange', respond)


@pytest.mark.parametrize('field,value', [('row', True), ('row', 3), ('booking_date', '2026-02-30'),
    ('account_delta', '0'), ('account_delta', '-3e6'), ('account_delta', 'NaN'),
    ('description', ' '), ('native_id', 'inject'), ('target_book', 'other')])
def test_manual_distrusts_child(monkeypatch, field, value):
    opts = dict(currency='EUR', product='deposit')
    facts = manual_csv.parse(CSV, **opts)
    facts['transactions'][0][field] = value
    reply(monkeypatch, facts)
    with pytest.raises(manual_csv.Invalid):
        service.Manual.parse(CSV, **opts)


def test_facts_must_match_scope_and_balance():
    facts = check.parse((DIR/'mapping.json').read_bytes(), (DIR/'fixtures/sample.csv').read_bytes())
    unit = facts['currency']
    validate = lambda: csv_facts.validate(facts, unit, identity_required=True)
    assert validate() == facts
    with pytest.raises(ValueError):
        csv_facts.validate(facts, 'ZZZ', identity_required=True)
    with pytest.raises(ValueError):
        csv_facts.validate(facts, unit, identity_required=False)
    facts['transactions'][0]['account_delta'] = '9999'
    with pytest.raises(ValueError):
        validate()


def test_stale_and_malformed_replies(monkeypatch):
    reply(monkeypatch, {}, wrong=True)
    with pytest.raises(ValueError, match="service_unavailable"):
        service.describe(b'{}')
    for response in (b'{}', b'{"error":1,"error":1}', b'[]', b'not json'):
        monkeypatch.setattr(service, '_exchange', lambda _: response)
        with pytest.raises(ValueError, match="service_unavailable"):
            service.describe(b'{}')


@pytest.mark.parametrize('body', [
    'raise SystemExit(4)',
    'print("incake-csv/2 fake", flush=True); input()',
    'import time; time.sleep(3)',
    'print("incake-csv/1 test",flush=True); import sys; sys.stdin.read(); print("x"*5000)',
])
def test_broken_child_never_falls_back(tmp_path, monkeypatch, body):
    path = tmp_path / 'fake.py'
    path.write_text(body)
    monkeypatch.setattr(service, "_command", lambda: [service.sys.executable, "-ISB", str(path)])
    monkeypatch.setattr(service, 'WORKER', path)
    monkeypatch.setattr(service, '_expected', lambda: b'incake-csv/1 test\n')
    monkeypatch.setattr(service, 'digest', lambda _: 'test')
    monkeypatch.setattr(service, 'MAX_REPLY', 1024)
    monkeypatch.setattr(service, 'TIMEOUT', .6)
    monkeypatch.setattr(manual_csv, 'parse', lambda *a, **k: pytest.fail('unsafe fallback'))
    with pytest.raises(manual_csv.Invalid, match='service_unavailable'):
        service.Manual.parse(CSV, currency='EUR', product='credit_card')


def test_mapping_only_receives_rule_bytes(monkeypatch):
    sent = []
    def respond(payload):
        sent.append(json.loads(payload))
        return json.dumps(dict(request=sha256(payload).hexdigest(), error="invalid_mapping_json"))
    monkeypatch.setattr(service, '_exchange', respond)
    with pytest.raises(ValueError, match='invalid_mapping_json'):
        service.describe(b'{}')
    assert sent == [['describe','e30=','',None,None]]
    with pytest.raises(ValueError, match='input_size'):
        service.Manual.parse(b'x'*(4194304+1), currency='EUR', product='deposit')
    assert len(sent) == 1


def test_real_child_isolated_or_stopped():
    opts = dict(currency='EUR', product='deposit')
    try:
        result = service.Manual.parse(CSV, **opts)
    except manual_csv.Invalid as error:
        assert error.code == 'service_unavailable'
        pytest.skip('OS sandbox unavailable. Release requires the standalone isolation probe.')
    assert result == manual_csv.parse(CSV, **opts)


def test_replaced_component_stops_before_start(monkeypatch, tmp_path):
    # Relative paths are fixed by the host. Simulate a changed file after its first check.
    for component in service.COMPONENTS:
        path = tmp_path / component
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
    original = service.digest(tmp_path)
    monkeypatch.setattr(service, "ROOT", tmp_path)
    monkeypatch.setattr(service, "_expected", lambda: b"incake-csv/1 " + original.encode() + b"\n")
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **kw: pytest.fail("started changed code"))
    (tmp_path / service.COMPONENTS[0]).write_bytes(b"changed")
    with pytest.raises(manual_csv.Invalid, match="service_unavailable"):
        service.Manual.parse(CSV, currency="EUR", product="deposit")


def test_excess_resident_memory_stops_before_input(monkeypatch, tmp_path):
    path = tmp_path / "wait.py"
    path.write_text("import time; time.sleep(5)")
    monkeypatch.setattr(service, "_command", lambda: [service.sys.executable, "-ISB", str(path)])
    monkeypatch.setattr(service, "WORKER", path)
    monkeypatch.setattr(service, "sys", type("Darwin", (), dict(platform="darwin", executable=service.sys.executable)))
    seen = []

    def oversized(pid):
        seen.append(pid)
        return 256 * 1024**2 + 1

    monkeypatch.setattr(service, "_memory", oversized)
    with pytest.raises(manual_csv.Invalid, match="service_unavailable"):
        service.Manual.parse(CSV, currency="EUR", product="deposit")
    assert len(seen) == 1


@pytest.mark.parametrize("exiting", [True, False])
def test_lost_task_info_requires_confirmed_exit(monkeypatch, exiting):
    from subprocess import TimeoutExpired
    from unittest.mock import Mock

    child = Mock(pid=123)
    child.poll.return_value = None
    child.wait.return_value = 0
    monkeypatch.setattr(service, "_memory", Mock(side_effect=OSError))
    if exiting:
        service._check_memory(child)
    else:
        child.wait.side_effect = TimeoutExpired("synthetic", .05)
        with pytest.raises(TimeoutExpired):
            service._check_memory(child)
    child.wait.assert_called_once_with(timeout=.05)


@pytest.mark.parametrize("changed", ["broker", "service", "source", "missing"])
def test_mac_xpc_stops_before_input_on_substitution(tmp_path, monkeypatch, changed):
    from types import SimpleNamespace

    contents = tmp_path / "Fixture.app/Contents"
    root = contents / "Resources/app"
    monkeypatch.setattr(service, "ROOT", root)
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="darwin"))
    broker = service._broker()
    assert broker == contents / "Helpers/CSVBroker.app/Contents/MacOS/CSVBroker"
    server = broker.parents[1] / "XPCServices/io.github.leslieeeth.incake.CSVBroker.Reader.xpc/Contents"
    binary = server / "MacOS/Reader"
    for exe in (broker, binary):
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"binary")
    for folder in (root, server / "Resources/app"):
        for name in service.COMPONENTS:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"original")
    expected = service._native_identity(broker)
    monkeypatch.setattr(service, "_verified_native", lambda exe: expected)
    assert service._command() == [str(broker)]
    if changed == "missing":
        broker.unlink()
    else:
        target = {"broker": broker, "service": binary, "source": server / "Resources/app" / service.COMPONENTS[0]}
        target[changed].write_bytes(b"changed")
    with pytest.raises(ValueError):
        service._command()


def test_mac_worker_rejects_direct_python_execution(monkeypatch):
    from core.adapters import csv_worker
    monkeypatch.setattr(csv_worker.ctypes, "CDLL", lambda name: object())
    with pytest.raises(RuntimeError, match="sandboxed service"):
        csv_worker._darwin()


def test_parser_blocks_python_metadata_even_when_native_stat_is_available():
    import subprocess
    program = """
import os, posix, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from core.adapters import csv_worker
assert os.stat("/")
csv_worker.ctypes.CDLL = lambda _: type("Service", (), {"incake_reader_isolated": lambda: 1})
def denied():
    raise PermissionError
csv_worker._network_probe = denied
csv_worker._darwin()
for fn in (os.stat, posix.lstat, Path.stat, open, os.readlink):
    try:
        fn(Path("/"))
    except PermissionError:
        continue
    raise AssertionError(fn)
"""
    subprocess.run([service.sys.executable, "-ISB", "-c", program, str(service.ROOT)], check=True, timeout=10)


@pytest.mark.parametrize("status", [-9, 1, 2, 4, 8, 16, 32, 36, 64, 70, 128])
def test_native_fixture_fails_closed(status):
    from tools.check_csv_isolation import require_denials
    with pytest.raises(RuntimeError) as error:
        require_denials(status)
    if status == 36:
        assert "metadata, credential denial" in str(error.value)


@pytest.mark.parametrize("reply", [b"", b"1 -1", b"bad", b"0 938 0 0 0 -34018",
                                   b"2 -1 0 0 0 -34018", b"1 -1 -50 -50 0 -50",
                                   b"1 -1 0 0 0 -25300", b"1 -1 0 0 2 -34018",
                                   b"1 -1 0 0 0 0", b"1 -1 0 -25294 0 -34018"])
def test_isolation_requires_complete_denial_evidence(reply):
    from subprocess import CompletedProcess
    from tools.check_csv_isolation import check_evidence
    with pytest.raises(RuntimeError):
        check_evidence(CompletedProcess([], 0, reply + b" -34018 1 1"), 938)


def test_isolation_requires_status_and_evidence():
    from subprocess import CompletedProcess
    from tools.check_csv_isolation import check_evidence
    evidence = b"1 -1 0 -34018 0 -34018 -34018 1 1"
    check_evidence(CompletedProcess([], 0, evidence), 938)
    with pytest.raises(RuntimeError):
        check_evidence(CompletedProcess([], 4, evidence), 938)


@pytest.mark.parametrize("extra", [b"", b"0 1 1", b"-25300 1 1", b"-34018 0 1", b"-34018 1 0"])
def test_isolation_checks_application_lookup_and_file_existence(extra):
    from subprocess import CompletedProcess
    from tools.check_csv_isolation import check_evidence
    with pytest.raises(RuntimeError):
        check_evidence(CompletedProcess([], 0, b"1 -1 0 -34018 0 -34018 " + extra), 938)


def test_native_resource_seal_is_checked_again(monkeypatch, tmp_path):
    import subprocess
    from unittest.mock import Mock
    exe = tmp_path / "Broker.app/Contents/MacOS/CSVBroker"
    verify = Mock(side_effect=[None, subprocess.CalledProcessError(1, "codesign")])
    monkeypatch.setattr(service.subprocess, "run", verify)
    monkeypatch.setattr(service, "_native_identity", lambda path: b"unchanged")
    assert service._verified_native(exe) == b"unchanged"
    with pytest.raises(subprocess.CalledProcessError):
        service._verified_native(exe)
    assert verify.call_count == 2
    assert "--deep" in verify.call_args.args[0]
