"""Read the ledger selected for a measurement and write its three fixed outputs."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import yaml

from core.adapters.accounting_engine_state import of_root
from core.adapters.valuation_account_files import read_effective as read_valuation_entries
from core.adapters.beancount_read import BeancountReadAdapter, read_ledger
from core.adapters.policy_documents import FilePolicyInputs
from core.contracts.month_files import MEASUREMENT_OUTPUTS


def _check_owned_output(name, text):
    if text.strip() and not text.startswith(f";; 本文件由 scripts/{MEASUREMENT_OUTPUTS[name]} 自动生成，勿手改"):
        raise ValueError(f"请先核对未引用的计量文件 {name}，无法确认其来源。")


def initialize_outputs(root, stage):
    """Stage empty month-end inputs alongside main.bean in the setup transaction."""
    from core.journal.parser import parser

    for name in MEASUREMENT_OUTPUTS:
        source = Path(root) / name
        if source.is_symlink() or source.resolve() != Path(root).resolve() / name:
            raise ValueError("月末计量文件不能位于链接目录。")
        raw = source.read_bytes() if source.is_file() else b""
        if raw:
            entries, errors, options = parser.parse_string(raw.decode("utf-8-sig"))
            if errors or entries or options.get("include") or options.get("plugin"):
                raise ValueError("已有月末计量记录，不能通过首次建账替换。")
        (stage / name).write_bytes(raw)
    linked, _ = BeancountReadAdapter().archive_inputs(stage)
    missing = [name for name in MEASUREMENT_OUTPUTS if name not in linked]
    for name in missing:
        _check_owned_output(name, (stage / name).read_text(encoding="utf-8-sig"))
    return "".join(f'include "{name}"\n' for name in missing)


def _write(root, filename, text):
    destination = Path(root) / "ledger" / filename
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination


@dataclass(frozen=True)
class FairValueBook:
    header: str
    records: tuple


def _fair_value_book(raw, source):
    from core.journal.parser import parser

    text = raw.decode('utf-8-sig')
    entries, errors, _ = parser.parse_string(text)
    if errors:
        raise ValueError(f'无法读取公允价值分录：{source}')
    if not entries:
        return FairValueBook(text.rstrip(), ())
    # Beancount returns date order; the generated file uses account order.
    entries.sort(key=lambda entry: entry.meta['lineno'])
    lines = text.splitlines(keepends=True)
    offsets = [entry.meta['lineno'] - 1 for entry in entries]
    records = tuple((entry, ''.join(lines[start:stop]).rstrip())
                    for entry, start, stop in zip(entries, offsets, [*offsets[1:], len(lines)], strict=True))
    return FairValueBook(''.join(lines[:offsets[0]]).rstrip(), records)


class MeasurementFiles:
    policy_files = FilePolicyInputs()
    ledger = staticmethod(read_ledger)
    version = staticmethod(of_root)
    valuation_entries = staticmethod(read_valuation_entries)

    @staticmethod
    def assets(root):
        with (Path(root) / "config" / "durables.yaml").open(encoding="utf-8") as source:
            return yaml.safe_load(source) or []

    @staticmethod
    def issued_depreciation_ids(root, months):
        """Keep the identity convention of each existing issued depreciation entry."""
        from core.journal.core.data import Transaction
        from core.journal.parser import parser
        from core.adapters.archive_records import latest_archive
        from core.adapters.monthly_records import has_issued
        from core.contracts.archive_paths import inputs_root

        by_file = defaultdict(set)
        result = {}
        for month in months:
            archive = latest_archive(root, month)
            if not archive and not has_issued(root, month):
                continue
            source = inputs_root(root, month, archive) if archive else Path(root)
            by_file[source / "ledger/depreciation.bean"].add(month)
            result[month] = set()
        for path, periods in by_file.items():
            if not path.is_file():
                continue
            raw = path.read_bytes()
            if b"durable_id:" not in raw:
                continue
            entries, errors, _ = parser.parse_string(raw.decode("utf-8"))
            if errors:
                raise ValueError(f"无法读取原发行折旧分录：{path.name}")
            for txn in entries:
                if isinstance(txn, Transaction) and "dep-auto" in txn.tags:
                    month = txn.date.strftime("%Y-%m")
                    asset_id = txn.meta.get("durable_id")
                    if month in periods and asset_id:
                        result[month].add((txn.date, asset_id))
        return result

    @staticmethod
    def depreciation(root, text):
        return _write(root, "depreciation.bean", text)

    @staticmethod
    def current_fair_value(root):
        path = Path(root) / 'ledger/fairvalue.bean'
        return _fair_value_book(path.read_bytes(), path.name) if path.is_file() else FairValueBook('', ())

    @staticmethod
    def previous_fair_value(root, before):
        """Choose and verify the most recent formal edition before the mutable period."""
        from core.adapters.archive_records import read_verified_edition
        from core.adapters.issuance_records import formal_archive
        from core.adapters.month_inventory import recorded_months
        from core.contracts.archive_paths import archive_dir

        for month in sorted((period for period in recorded_months(root) if period < before), reverse=True):
            if not (archive := formal_archive(root, month)):
                continue
            edition = archive_dir(root, month, archive)
            manifest, _ = read_verified_edition(edition)
            rel = 'inputs/ledger/fairvalue.bean'
            recorded = manifest['files'].get(rel)
            if recorded is None:
                return month, FairValueBook('', ())
            raw = (edition / rel).read_bytes()
            if sha256(raw).hexdigest() != recorded['sha256']:
                raise ValueError(f'{month} 的公允价值分录与发行归档不符。')
            return month, _fair_value_book(raw, f'{month} {archive}')
        return None

    @staticmethod
    def fair_value(root, text):
        return _write(root, "fairvalue.bean", text)

    @staticmethod
    def is_closed(root, month):
        from core.adapters.issuance_records import is_closed

        return is_closed(root, month)

    @staticmethod
    def exchange(root, text):
        from core.adapters.json_files import atomic_bytes

        path = Path(root) / "ledger" / "fxreval.bean"
        atomic_bytes(path, text.encode("utf-8"))
        return path


def _affects_issued_period(root, start):
    from core.adapters import archive_index
    from core.adapters.month_inventory import recorded_months
    from core.adapters.monthly_records import has_issued
    from core.contracts.request_memo import fresh

    with fresh():
        for month in recorded_months(root):
            if month < start:
                continue
            if has_issued(root, month):
                return True
            # The receipt index also remembers successful reclaimed editions.
            receipts = archive_index._index(root, month)["versions"]
            if any(row.get("successful") or row.get("reclaimed") for row in receipts.values()):
                return True
    return False


class IssuanceMeasurementFiles(MeasurementFiles):
    """Repair missing generated inputs on an authorized close, never on reads or replay."""

    def _publish(self, root, name, text, write):
        from core.journal.core.data import Custom
        from core.journal.parser import parser
        from core.domain.counterparty_settlement import EDITION
        from core.adapters.initialization_state import first_month
        from core.adapters.json_files import atomic_bytes
        if not first_month(root):
            return write(root, text)
        root = Path(root).resolve()
        target = root / name
        main = root / "main.bean"
        if target.is_symlink() or target.resolve() != target or main.is_symlink():
            raise ValueError("月末计量文件路径异常，请核对账本。")
        # Most initialized ledgers have direct includes. Only walk nested
        # declarations and glob matches for a potential missing link.
        if name in parser.parse_file(str(main))[2].get("include", ()):
            return write(root, text)
        reader = BeancountReadAdapter()
        if name in reader.archive_inputs(root)[0]:
            return write(root, text)

        # Older initialized books may contain a detached output with real
        # entries. Never silently bring omitted history into a later edition.
        prior = target.read_bytes().decode("utf-8-sig") if target.exists() else ""
        _check_owned_output(name, prior)
        dates = []
        for detached, data in ((True, prior), (False, text)):
            entries, errors, options = parser.parse_string(data)
            if errors or options.get("include") or options.get("plugin"):
                raise ValueError(f"未引用的计量文件 {name} 无法核实，请核对账本。")
            # A past detached settlement-version marker is not a posting.
            # Earlier unbooked entries and every newly linked row still count.
            dates.extend(entry.date.isoformat()[:7] for entry in entries
                         if not (detached and isinstance(entry, Custom) and entry.type == EDITION))
        if not dates:
            return write(root, text)
        start = min(dates)
        if _affects_issued_period(root, start):
            raise ValueError(f"{start} 起的月末计量记录未纳入已出具报表，请先核对历史报表并办理更正。")
        original = main.read_bytes()
        result = write(root, text)
        # A wildcard might now include a previously absent output.
        if name not in reader.archive_inputs(root)[0]:
            if main.read_bytes() != original:
                raise ValueError("主账簿已变化，请重新核对后结账。")
            newline = b"\r\n" if b"\r\n" in original else b"\n"
            join = b"" if original.endswith(b"\n") else newline
            directive = f'include "{name}" ; measurement-from {start}'
            atomic_bytes(main, original + join + directive.encode("utf-8") + newline)
        return result

    def depreciation(self, root, text):
        return self._publish(root, "ledger/depreciation.bean", text, super().depreciation)

    def fair_value(self, root, text):
        return self._publish(root, "ledger/fairvalue.bean", text, super().fair_value)

    def exchange(self, root, text):
        return self._publish(root, "ledger/fxreval.bean", text, super().exchange)
