"""Independent synthetic fixtures generated from the pinned layout roles."""
import configparser
import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from incake_connectors import check, convert

# Literal date specimens. Different dates in the non-selected columns detect
# silent fallbacks and column inversions, even with the same date syntax.
DATE_SAMPLES = {
    "Y-m-d": ("2026-02-17", "2026-02-18", "2026-01-31"),
    "d/m/Y": ("17/02/2026", "18/02/2026", "31/01/2026"),
    "d.m.Y": ("17.02.2026", "18.02.2026", "31.01.2026"),
    "d-m-Y": ("17-02-2026", "18-02-2026", "31-01-2026"),
    "Ymd": ("20260217", "20260218", "20260131"),
    "m/d/Y": ("02/17/2026", "02/18/2026", "01/31/2026"),
    "Y/m/d": ("2026/02/17", "2026/02/18", "2026/01/31"),
    "d/n/Y": ("17/2/2026", "18/2/2026", "31/1/2026"),
    "j/m/Y": ("17/02/2026", "18/02/2026", "31/01/2026"),
    "n/j/Y": ("2/17/2026", "2/18/2026", "1/31/2026"),
    "fr:d/m/Y": ("17/02/2026", "18/02/2026", "31/01/2026"),
    "m#d#Y": ("02/17/2026", "02/18/2026", "01/31/2026"),
    "d/m/y": ("17/02/26", "18/02/26", "31/01/26"),
    "d.m.y": ("17.02.26", "18.02.26", "31.01.26"),
    "Y.m.d": ("2026.02.17", "2026.02.18", "2026.01.31"),
    "Y.m.d.": ("2026.02.17.", "2026.02.18.", "2026.01.31."),
    "d M y": ("17 Feb 26", "18 Feb 26", "31 Jan 26"),
    "d M Y": ("17 Feb 2026", "18 Feb 2026", "31 Jan 2026"),
    "d M, Y": ("17 Feb, 2026", "18 Feb, 2026", "31 Jan, 2026"),
    "M d, Y": ("Feb 17, 2026", "Feb 18, 2026", "Jan 31, 2026"),
    "d-b-Y": ("17-Feb-2026", "18-Feb-2026", "31-Jan-2026"),
    "H:i, d/m/Y": ("23:59, 17/02/2026", "00:00, 18/02/2026", "12:34, 31/01/2026"),
    "d/m/Y H:i": ("17/02/2026 23:59", "18/02/2026 00:00", "31/01/2026 12:34"),
    "d-m-Y / H:M": ("17-02-2026 / 23:59", "18-02-2026 / 00:00", "31-01-2026 / 12:34"),
    "m/d/Y g:i:s a": ("02/17/2026 9:10:55 pm", "02/18/2026 1:00:00 am", "01/31/2026 12:34:00 pm"),
    "Y-m-d H:i:s": ("2026-02-17 23:59:59", "2026-02-18 00:00:00", "2026-01-31 12:34:00"),
    "Y-m-d H:i:s.v": ("2026-02-17 23:59:59.999", "2026-02-18 00:00:00.001", "2026-01-31 12:34:00.000"),
    "Y-m-d H:M:S +0000": ("2026-02-17 23:59:59 +0000", "2026-02-18 00:00:00 +0000", "2026-01-31 12:34:00 +0000"),
}
# Layout.inspect strips percent signs from bank2ynab's strftime tokens.
DATE_SAMPLES["d b y"] = DATE_SAMPLES["d M y"]
DATE_SAMPLES["d b Y"] = DATE_SAMPLES["d M Y"]
DATE_SAMPLES["Y-m-d H:M:S"] = DATE_SAMPLES["Y-m-d H:i:s"]


@dataclass(frozen=True)
class Layout:
    roles: tuple[str, ...]
    delimiter: str
    dates: str
    head: int
    tail: int

    @classmethod
    def inspect(cls, raw, section):
        if section is None:
            item = json.loads(raw.decode("utf-8-sig"))
            if type(item) is not dict or type(item.get("headers")) is not bool or type(item.get("roles")) is not list:
                raise ValueError("layout")
            delim = {"comma": ",", "semicolon": ";", "tab": "\t"}[item["delimiter"]]
            shape = cls(tuple(item["roles"]), delim, item["date"], int(item["headers"]), 0)
        else:
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read_string(raw.decode("utf-8-sig"))
            item = cfg[section]
            shape = cls(tuple(v.strip().lower() for v in item["Input Columns"].split(",")),
                        item["Source CSV Delimiter"].replace("\\t", "\t"),
                        item["Date Format"].replace("%", ""),
                        int(item["Header Rows"]), int(item["Footer Rows"]))
        if not (1 <= len(shape.roles) <= 256 and all(type(r) is str for r in shape.roles)
                and shape.delimiter in (",", ";", "\t") and shape.dates in DATE_SAMPLES
                and 0 <= shape.head <= 64 and 0 <= shape.tail <= 64):
            raise ValueError("layout")
        return shape

    @property
    def header(self):
        return [f"Field{i}" for i in range(len(self.roles))] if self.head else None

    @property
    def identities(self):
        return [i for i, r in enumerate(self.roles) if r in ("account-iban", "account-number")]

    @property
    def date_role(self):
        return next(r for r in ("date_book", "date_transaction", "date") if r in self.roles)

    @property
    def description_role(self):
        return next(r for r in ("description", "payee", "memo") if self.roles.count(r) == 1)

    def movements(self):
        """Write source rows from the upstream field descriptions, never the mapping under test."""
        first, last, other = DATE_SAMPLES[self.dates]
        rows = []
        for n in range(3):
            debit = n < 2
            cells = [""] * len(self.roles)
            for i, role in enumerate(self.roles):
                if role == self.date_role:
                    cells[i] = first if debit else last
                elif role.startswith("date_"):
                    cells[i] = other
                elif role == self.description_role:
                    cells[i] = "Paper, pens;\n合成" if debit else "Refund"
                elif role in ("payee", "memo", "opposing-name", "note"):
                    cells[i] = "Unused"
                elif role in ("amount", "inflow", "outflow"):
                    if "inflow" in self.roles and "outflow" in self.roles:
                        cells[i] = ("7.00" if debit else "") if role == "outflow" else ("" if debit else "3.25")
                    elif role == "outflow":
                        cells[i] = "7.00" if debit else "-3.25"
                    else:
                        cells[i] = "-7.00" if debit else "3.25"
                elif role == "amount_debit" and debit:
                    cells[i] = "7.00"
                elif role == "amount_credit" and not debit:
                    cells[i] = "3.25"
                elif role in ("currency-code", "currency-name"):
                    cells[i] = "EUR"
                elif role == "external-id":
                    cells[i] = f"TX-{n}"
                elif i in self.identities:
                    cells[i] = "TEST-OWNER" if i == self.identities[0] else "TEST-SECOND"
                elif role in ("opposing-iban", "opposing-number"):
                    cells[i] = f"TEST-OTHER-{n}"
            rows.append(cells)
        return rows

    def encode(self, rows, *, bad_header=False, bad_margin=False):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, delimiter=self.delimiter)
        if self.head:
            for _ in range(self.head - 1):
                writer.writerow(rows[0] if bad_margin else ["PREAMBLE"])
            writer.writerow(self.header[::-1] if bad_header else self.header)
        writer.writerows(rows)
        for _ in range(self.tail):
            writer.writerow(rows[0] if bad_margin else ["END"])
        return stream.getvalue().encode("utf-8")


def _expected(layout):
    first = layout.head + 1
    return [
        (first, "2026-02-17", "Paper, pens;\n合成", "-7.00", "TX-0"),
        (first + 1, "2026-02-17", "Paper, pens;\n合成", "-7.00", "TX-1"),
        (first + 2, "2026-02-18", "Refund", "3.25", "TX-2"),
    ]


def _invalid_inputs(layout, rows, hint):
    date = layout.roles.index(layout.date_role)
    desc = layout.roles.index(layout.description_role)

    def changed(index, value):
        copy = [r[:] for r in rows]
        copy[1][index] = value
        return layout.encode(copy)

    yield "extra_column", layout.encode([rows[0], rows[1] + ["extra"], rows[2]]), hint
    yield "invalid_date", changed(date, "?"), hint
    yield "empty_date", changed(date, ""), hint
    swapped = [r[:] for r in rows]
    swapped[1][date], swapped[1][desc] = swapped[1][desc], swapped[1][date]
    yield "same_width_swap", layout.encode(swapped), hint
    if layout.head:
        yield "reordered_header", layout.encode(rows, bad_header=True), hint
    if layout.head > 1 or layout.tail:
        yield "hidden_movement", layout.encode(rows, bad_margin=True), hint
    for n, pos in enumerate(layout.identities):
        yield f"mixed_owner_{n}", changed(pos, "TEST-DIFFERENT"), hint
        yield f"empty_owner_{n}", changed(pos, ""), hint
    if hint is None:
        pos = next(i for i, r in enumerate(layout.roles) if r in ("currency-code", "currency-name"))
        yield "empty_currency", changed(pos, ""), "EUR"
        yield "mixed_currency", changed(pos, "USD"), None
        yield "hint_conflict", layout.encode(rows), "USD"
    else:
        yield "missing_currency_hint", layout.encode(rows), None
    if "amount_credit" in layout.roles or {"outflow", "inflow"} <= set(layout.roles):
        pos = next(i for i, r in enumerate(layout.roles) if r in ("amount_credit", "inflow"))
        yield "ambiguous_direction", changed(pos, "7.00"), hint


def probe(raw, *, source, index, section=None, product="deposit"):
    result = {"index": index, "source": source, "converted": False, "preview": False,
              "rejected": [], "assumptions": [], "blockers": []}
    stage = "read_format"
    try:
        spec = Layout.inspect(raw, section)
        # Only structural fields contribute. No account defaults, filenames or
        # unrelated sections are hashed or copied into the evidence.
        result["layout_sha256"] = sha256(json.dumps(asdict(spec), sort_keys=True).encode()).hexdigest()
        options = dict(source=source, section=section, header=spec.header, product=product,
                       format_id=f"synthetic-{index}")
        extra = {}
        if len(spec.identities) > 1:
            extra["identity_index"] = spec.identities[0]
            result["assumptions"].append("identifier_order_unverified")
        if "currency-name" in spec.roles:
            extra["currency_name_is_code"] = True
            result["assumptions"].append("currency_name_unverified")
        for option in extra:
            withhold = {key: value for key, value in extra.items() if key != option}
            try:
                convert.convert(raw, **options, **withhold)
            except ValueError:
                result["rejected"].append("unconfirmed_" + option)
            else:
                result["blockers"].append("accepted_unconfirmed_" + option)
        stage = "convert"
        mapping = convert.convert(raw, **options, **extra)
        encoded = json.dumps(mapping).encode()
        check.mapping(encoded)
        result["converted"] = True
        if mapping.get("product", "deposit") != product:
            result["blockers"].append("product_changed")
        stage = "sample"
        rows = spec.movements()
        hint = None if {"currency-code", "currency-name"}.intersection(spec.roles) else "EUR"
        result.update(header=bool(spec.head), date_role=spec.date_role,
                      currency_hint=bool(hint), account_columns=len(spec.identities))
        stage = "preview"
        if len(spec.identities) == 2:
            # Test both *explicit* choices on the invented pair. No real column
            # is recommended or selected as the owner's authoritative evidence.
            alternate = convert.convert(raw, **options, **{**extra, "identity_index": spec.identities[1]})
            second = check.parse(json.dumps(alternate).encode(), spec.encode(rows), currency_hint=hint)
            if second["identity_evidence"] != "TEST-SECOND":
                result["blockers"].append("alternate_identity")
        facts = check.parse(encoded, spec.encode(rows), currency_hint=hint)
        tx = [(t["row"], t["booking_date"], t["description"], t["account_delta"], t["native_id"])
              for t in facts["transactions"]]
        expected = _expected(spec)
        if "external-id" not in spec.roles:
            expected = [(*row[:-1], None) for row in expected]
        if tx != expected or facts["record_count"] != 3:
            result["blockers"].append("transactions")
        if facts["identity_evidence"] != ("TEST-OWNER" if spec.identities else None) or facts["currency"] != "EUR":
            result["blockers"].append("scope")
        if facts["coverage"] != {"declared": [], "observed": {"start": "2026-02-17", "end": "2026-02-18"}}:
            result["blockers"].append("coverage")
        result["preview"] = not result["blockers"]
        stage = "counterexample"
        for name, data, context in _invalid_inputs(spec, rows, hint):
            try:
                check.parse(encoded, data, currency_hint=context)
            except check.Invalid:
                result["rejected"].append(name)
            else:
                result["blockers"].append("accepted_" + name)
    except (ValueError, TypeError, KeyError, IndexError, StopIteration, RecursionError, configparser.Error, csv.Error):
        # Never propagate configparser exceptions, pathnames, account fields or CSV content.
        result["blockers"].append(stage)
    return result
