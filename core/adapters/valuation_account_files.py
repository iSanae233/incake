"""Recover stripped valuation declarations from the preceding formal edition."""
from collections import Counter
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from core.journal.core.data import Close, Open, Transaction
from core.journal.parser import parser

from core.adapters.archive_records import read_verified_edition
from core.adapters.issuance_records import formal_archive
from core.adapters.month_inventory import recorded_months
from core.read_context import file_bytes
from core.contracts import request_memo
from core.contracts.account_declaration_rows import MEASUREMENT_FIELDS
from core.contracts.archive_paths import archive_dir
from core.contracts.period import month_last_day
from core.domain.accounting_policy import functional_currency, unit_cost, with_measurement_bindings
from core.domain.account_vocabulary import is_fvadj


def _frozen_chart(root, month):
    def read():
        prior = ((period, edition) for period in sorted(recorded_months(root), reverse=True)
                 if period < month and (edition := formal_archive(root, period)))
        issued = next(prior, None)
        if issued is None:
            return ()
        target = archive_dir(root, *issued)
        manifest, _ = read_verified_edition(target)
        relative = "inputs/accounts.bean"
        expected = manifest["files"].get(relative)
        if expected is None:
            return ()
        raw = file_bytes(target / relative)
        if sha256(raw).hexdigest() != expected["sha256"]:
            raise ValueError("前期发行科目表与归档清单不符。")
        entries, errors, _ = parser.parse_string(raw.decode("utf-8-sig"))
        if errors:
            raise ValueError("前期发行科目表无法读取。")
        return tuple(entries)

    return request_memo.memo("frozen-valuation-chart", (str(root), month), read)


def _chart(entries, day):
    closed = {entry.account for entry in entries if isinstance(entry, Close) and entry.date <= day}
    return {entry.account: entry for entry in entries if isinstance(entry, Open) and entry.date <= day
            and entry.account not in closed and entry.meta.get("cn_l1") == "交易性金融资产"}


def _same_account(current, previous):
    return (current.date, current.currencies, current.booking) == (previous.date, previous.currencies, previous.booking)


def recovered(root, month, entries, policy):
    """Only restore the same surviving declarations, never a new registration."""
    day = month_last_day(month)
    current = _chart(entries, day)
    configured = unit_cost(policy, entries, through=day)
    adjustment_accounts = {adj for _, adj in configured.values()}
    candidates = {name for name in current.keys() - adjustment_accounts
                  if is_fvadj(name) and not current[name].meta.keys() & set(MEASUREMENT_FIELDS)}
    if not candidates:
        return {}
    truncated = {p.account for entry in entries if isinstance(entry, Transaction) and entry.date <= day
                 and "fv-auto" in (entry.tags or ()) for p in entry.postings
                 if p.account in candidates and getattr(p.units, "currency", None) == functional_currency(policy)}
    if not truncated:
        return {}
    frozen = _chart(_frozen_chart(root, month), day)
    confirmed = unit_cost({}, tuple(frozen.values()), through=day)
    candidates = Counter(entry.meta["measured_position"] for entry in frozen.values()
                         if entry.meta.get("measured_position") and entry.meta.get("measurement_currency"))
    return {adj: {key: frozen[adj].meta[key] for key in MEASUREMENT_FIELDS if key in frozen[adj].meta}
            for base, (_, adj) in confirmed.items()
            if adj in truncated and adj not in adjustment_accounts and base not in configured
            and candidates[base] == 1 and base in current and _same_account(current[base], frozen[base]) and _same_account(current[adj], frozen[adj])}


def read_effective(root, month, entries, policy):
    return with_measurement_bindings(entries, recovered(root, month, entries, policy))


def _chart_update(root, restored):
    """Prepare a byte-preserving metadata patch for an already admitted writer."""
    if not restored:
        return None
    path = Path(root) / "accounts.bean"
    raw = path.read_bytes()
    entries, errors, _ = parser.parse_string(raw.decode("utf-8-sig"))
    placements = {entry.meta["lineno"]: restored[entry.account] for entry in entries
                  if isinstance(entry, Open) and entry.account in restored
                  and not entry.meta.keys() & set(MEASUREMENT_FIELDS)}
    if errors or len(placements) != len(restored):
        raise ValueError("当前科目表有变化，无法安全恢复投资计量依据。")
    newline = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8").splitlines(keepends=True)
    for number, metadata in placements.items():
        extra = [f"  {key}: " + (str(value) if isinstance(value, date) else json.dumps(value))
                 for key, value in metadata.items()]
        lines[number - 1] = newline.join((lines[number - 1].rstrip("\r\n"), *extra, ""))
    return path, "".join(lines).encode("utf-8")


def posting_recovery(root, month, policy):
    """Read declaration and generated inputs without validating unfinished postings."""
    root = Path(root)
    generated = root / "ledger/fairvalue.bean"
    if not generated.is_file():
        return {}
    _, _, options = parser.parse_file(str(root / "main.bean"))
    if "ledger/fairvalue.bean" not in options.get("include", ()):
        return {}
    chart, _, _ = parser.parse_file(str(root / "accounts.bean"))
    valuation, _, _ = parser.parse_file(str(generated))
    return recovered(root, month, [*chart, *valuation], policy)


def restore_for_posting(root, restored, writer):
    """Use the already admitted apply writer and its rollback."""
    if patch := _chart_update(root, restored):
        writer.replace(*patch)


@contextmanager
def publish_recovered_chart(root, restored):
    """Freeze the recovered facts only at issuance, rolling back on failure."""
    from core.adapters.account_declaration_file import ManualCounterWriter

    writer = ManualCounterWriter(root)
    path, data = _chart_update(root, restored)
    writer.replace(path, data)
    try:
        yield
    except BaseException:
        ManualCounterWriter(root).replace(path, writer.previous)
        raise
