"""Offline reference reader for the statement facts contract. Python 3.12+, stdlib only."""
import argparse
from bisect import bisect_right
from collections import deque
import csv
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys


class Invalid(ValueError):
    """Only safe, fixed codes and logical record numbers may reach the console."""


def require(ok, code, row=None):
    if not ok:
        raise Invalid(f"{code} (row {row})" if row else code)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate_key")
    return dict(pairs)


def mapping(raw):
    require(len(raw) <= 16384, "mapping_size")
    try:
        m = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError):
        raise Invalid("invalid_mapping_json") from None
    required = {"id", "revision", "encoding", "delimiter", "date", "decimal", "columns"}
    require(type(m) is dict and required <= set(m) <= required | {"layout", "product"}, "mapping_keys")
    require(isinstance(m["id"], str) and re.fullmatch("[a-z][a-z0-9-]{0,63}", m["id"]), "format_id")
    require(type(m["revision"]) is int and m["revision"] > 0, "revision")
    require(m["encoding"] in ("utf-8", "utf-8-sig", "cp1252") and
            m["delimiter"] in (",", ";", "\t") and m["decimal"] in (".", ",") and
            isinstance(m["date"], str) and m["date"] in DATES and
            m.get("product", "deposit") in ("deposit", "credit_card"), "format_options")
    cols = m["columns"]
    require(isinstance(cols, dict), "column_mapping")
    if "layout" in m:
        validate_layout(m["layout"], cols)
    else:
        require(all(isinstance(v, str) and v.strip() and len(v) <= 128
                    for v in cols.values()), "column_names")
    keys = set(cols)
    amounts = keys & {"delta", "debit", "credit"}
    required = {"booking_date", "description"}
    require(required <= keys <= required | amounts | {
        "currency", "identity", "identity_check", "native_id", "start", "end", "opening", "closing"
    } and amounts in ({"delta"}, {"debit", "credit"}) and
            ("currency" in keys or "product" in m) and
            ("identity_check" not in keys or ("layout" in m and "identity" in keys)) and
            ("start" in keys) == ("end" in keys) and
            (not {"opening", "closing"} & keys or "start" in keys) and
            len(set(cols.values())) == len(cols), "column_mapping")
    return m


# Only these local patterns are executable. A mapping selects a name and never
# supplies a regex, locale or clock. Keep the original seven widths strict.
_Y, _M, _D = r"(?P<year>[0-9]{4})", r"(?P<month>[0-9]{2})", r"(?P<day>[0-9]{2})"
_MON = r"(?P<month>[a-z]{3})"
_MONTHS = {name: i for i, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_HM = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
_HMS = _HM + r":[0-5][0-9]"
_ISO = f"{_Y}-{_M}-{_D}"
_DMY = f"{_D}/{_M}/{_Y}"
_SEP = r"[;:/.,()-]"  # PHP's # token
_DATES = {
    "YMD": _ISO, "DMY": _DMY, "DMY_DOT": rf"{_D}\.{_M}\.{_Y}",
    "DMY_DASH": f"{_D}-{_M}-{_Y}", "YMD_COMPACT": _Y + _M + _D,
    "MDY": f"{_M}/{_D}/{_Y}", "YMD_SLASH": f"{_Y}/{_M}/{_D}",
    "YMD_DOT": rf"{_Y}\.{_M}\.{_D}", "YMD_DOT_END": rf"{_Y}\.{_M}\.{_D}\.",
    "DMY_FLEX_MONTH": rf"{_D}/(?P<month>[0-9]{{1,2}})/{_Y}",
    "DMY_FLEX_DAY": rf"(?P<day>[0-9]{{1,2}})/{_M}/{_Y}",
    "MDY_FLEX": r"(?P<month>[0-9]{1,2})/(?P<day>[0-9]{1,2})/" + _Y,
    "MDY_SEP": _M + _SEP + _D + _SEP + _Y,
    "D_MON_Y": f"{_D} {_MON} {_Y}", "D_MON_Y_DASH": f"{_D}-{_MON}-{_Y}",
    "D_MON_COMMA_Y": f"{_D} {_MON}, {_Y}", "MON_D_COMMA_Y": f"{_MON} {_D}, {_Y}",
    "YMD_HMS": f"{_ISO} {_HMS}", "YMD_HMS_MS": rf"{_ISO} {_HMS}\.[0-9]{{3}}",
    "YMD_HMS_UTC": rf"{_ISO} {_HMS} \+0000",
    "DMY_HM": f"{_DMY} {_HM}", "HM_DMY": f"{_HM}, {_DMY}",
    "DMY_DASH_HM": f"{_D}-{_M}-{_Y} / {_HM}",
    "MDY_HMS_12": f"{_M}/{_D}/{_Y} " + r"(?:0?[1-9]|1[0-2]):[0-5][0-9]:[0-5][0-9] [ap]m",
}
# Two-digit years use distinct, fixed windows in PHP and POSIX. Capture
# the pivot in the mapping ID so historical replay needs no upstream config.
for _pivot in (69, 70):
    _yy = r"(?P<year>[0-9]{2})"
    _DATES[f"DMY_YY_{_pivot}"] = f"{_D}/{_M}/{_yy}"
    _DATES[f"DMY_DOT_YY_{_pivot}"] = rf"{_D}\.{_M}\.{_yy}"
    _DATES[f"D_MON_YY_{_pivot}"] = f"{_D} {_MON} {_yy}"
DATES = {name: re.compile(pattern, re.ASCII | re.IGNORECASE) for name, pattern in _DATES.items()}
_V1_DATES = frozenset({"YMD", "DMY", "DMY_DOT", "DMY_DASH", "YMD_COMPACT", "MDY", "YMD_SLASH"})


def date_protocol(style):
    """Minimum mapping protocol, independent of catalog and receipt versions."""
    require(isinstance(style, str) and style in DATES, "format_options")
    return 1 if style in _V1_DATES else 2


def validate_layout(layout, cols):
    require(type(layout) is dict and set(layout) == {"header", "width", "skip", "footer", "reverse"},
            "layout")
    width, header = layout["width"], layout["header"]
    require(type(width) is int and 1 <= width <= 256 and
            all(type(layout[k]) is int and 0 <= layout[k] <= 64 for k in ("skip", "footer"))
            and type(layout["reverse"]) is bool, "layout")
    require(header is None or (isinstance(header, list) and len(header) == width and
            all(isinstance(v, str) and v.strip() and v.isprintable() and len(v) <= 256 for v in header)
            and len(set(header)) == width),
            "layout_header")
    require(all(type(v) is int and 0 <= v < width for v in cols.values()), "column_index")
    # Never reverse a debit/credit pair or infer a sign for balance declarations.
    require(not layout["reverse"] or ("delta" in cols and not {"opening", "closing"} & cols.keys()),
            "direction")


def parse_day(value, style, row):
    match = DATES[style].fullmatch(value)
    require(match, "date", row)
    year = int(match["year"])
    if len(match["year"]) == 2:
        pivot = int(style.rsplit("_", 1)[1])
        year += 2000 if year < pivot else 1900
    month = match["month"]
    try:
        number = int(month) if month.isdecimal() else _MONTHS[month.lower()]
        return date(year, number, int(match["day"])).isoformat()
    except (ValueError, KeyError):
        raise Invalid(f"date (row {row})") from None


def money(value, sep, row):
    require(re.fullmatch(r"-?(0|[1-9][0-9]{0,23})([" + sep + r"][0-9]{1,12})?", value),
            "amount", row)
    return value.replace(sep, ".")


def reconcile(periods, entries):
    ordered = sorted(periods, key=lambda p: p["start"])
    starts = [p["start"] for p in ordered]
    for a, b in zip(ordered, ordered[1:]):
        require(a["end"] < b["start"], "period_overlap", b["row"])
        if (date.fromisoformat(b["start"])-date.fromisoformat(a["end"])).days == 1:
            if a["closing"] is not None and b["opening"] is not None:
                require(Decimal(a["closing"]) == Decimal(b["opening"]), "balance_chain", b["row"])
    if ordered:
        # 24 integer + 12 fractional digits and at most 50,000 summed amounts.
        with localcontext() as ctx:
            ctx.prec = 48
            totals = [Decimal(0)] * len(ordered)
            for entry in entries:
                day = entry["booking_date"]
                i = bisect_right(starts, day) - 1
                require(i >= 0 and day <= ordered[i]["end"], "outside_period", entry["row"])
                totals[i] += Decimal(entry["account_delta"])
            for p, total in zip(ordered, totals):
                if p["opening"] is not None and p["closing"] is not None:
                    require(Decimal(p["opening"]) + total == Decimal(p["closing"]), "balance", p["row"])


def records(reader, m):
    """Keep logical record numbers even for preambles, quoted newlines and trailers."""
    fields = m["columns"]
    lines = enumerate(reader, 1)
    if "layout" not in m:
        _, header = next(lines, (None, None))
        require(header and len(header) == len(fields) and set(header) == set(fields.values()), "header")
        indices = {k: header.index(v) for k, v in fields.items()}
        width, footer = len(header), 0
    else:
        layout = m["layout"]
        width, footer, indices = layout["width"], layout["footer"], fields
        for _ in range(layout["skip"]):
            row, cells = next(lines, (None, None))
            require(cells is not None, "missing_preamble")
            check_margin(cells, row, indices, m["date"])
        if layout["header"] is not None:
            _, header = next(lines, (None, None))
            require(header == layout["header"], "header")
    pending = deque()
    for pair in lines:
        pending.append(pair)
        if len(pending) <= footer:
            continue
        row, cells = pending.popleft()
        require(len(cells) == width, "column_count", row)
        yield row, {k: cells[i] for k, i in indices.items()}
    require(len(pending) == footer, "missing_footer")
    for row, cells in pending:
        check_margin(cells, row, indices, m["date"])


def check_margin(cells, row, indices, style):
    # A changed header/trailer count must not drop a dated movement silently.
    for key in ("delta", "debit", "credit", "start", "end"):
        index = indices.get(key)
        if index is not None and index < len(cells) and cells[index].strip():
            require(not any(c.isdigit() for c in cells[index]), "unexpected_record", row)
    column = indices["booking_date"]
    if column < len(cells):
        text = cells[column]
        require(not DATES[style].search(text) and
                not re.search(r"[0-9]{1,4}[./-][0-9]{1,2}[./-][0-9]{1,4}|[0-9]{8}", text),
                "unexpected_record", row)


def parse(raw_mapping, data, *, currency_hint=None):
    m = mapping(raw_mapping)
    require(len(data) <= 4 * 1024 * 1024, "input_size")
    if currency_hint is not None:
        require(isinstance(currency_hint, str) and re.fullmatch("[A-Z]{3}", currency_hint), "currency")
    require("currency" in m["columns"] or currency_hint is not None, "currency_required")
    try:
        source = data.decode(m["encoding"])
    except UnicodeError:
        raise Invalid("encoding") from None
    require("\x00" not in source, "nul")
    reader = csv.reader(io.StringIO(source, newline=""), delimiter=m["delimiter"], strict=True)
    periods, entries = [], []
    identity = secondary = currency = None
    count = 0
    try:
        for row, r in records(reader, m):
            count += 1
            require(count <= 50000, "record_limit", row)
            account, other = r.get("identity"), r.get("identity_check")
            for value in (account, other):
                if value is not None:
                    require(value and value.strip() == value and len(value) <= 256 and value.isprintable(),
                            "identity", row)
            unit = r.get("currency", currency_hint)
            require(re.fullmatch("[A-Z]{3}", unit), "currency", row)
            if count == 1:
                identity, secondary, currency = account, other, unit
            require((account, other, unit) == (identity, secondary, currency), "mixed_scope", row)
            require(currency_hint is None or currency_hint == unit, "currency", row)
            if r.get("start") or r.get("end"):
                require(len(periods) < 512, "period_limit", row)
                require(not any(r.get(k) for k in ("booking_date", "description", "native_id",
                                                    "delta", "debit", "credit")), "mixed_row", row)
                start = parse_day(r["start"], m["date"], row)
                end = parse_day(r["end"], m["date"], row)
                require(start <= end, "period_order", row)
                periods.append({"row": row, "start": start, "end": end, **{
                    k: money(r[k], m["decimal"], row) if r.get(k) else None
                    for k in ("opening", "closing")}})
                continue
            require(not (r.get("opening") or r.get("closing")), "misplaced_balance", row)
            day = parse_day(r["booking_date"], m["date"], row)
            if "delta" in r:
                delta = money(r["delta"], m["decimal"], row)
                if m.get("layout", {}).get("reverse"):
                    delta = delta[1:] if delta.startswith("-") else "-" + delta
            else:
                require(bool(r["debit"]) != bool(r["credit"]), "direction", row)
                value = money(r["debit"] or r["credit"], m["decimal"], row)
                require(not value.startswith("-"), "direction", row)
                delta = ("-" if r["debit"] else "") + value
            require(len(r.get("native_id", "")) <= 256 and len(r["description"]) <= 4096, "text_limit", row)
            entries.append({"row": row, "booking_date": day, "native_id": r.get("native_id") or None,
                            "description": r["description"], "account_delta": delta})
    except csv.Error:
        raise Invalid(f"malformed_csv (row {count+2})") from None
    require(count and count == len(periods) + len(entries), "empty_or_unaccounted")
    reconcile(periods, entries)
    days = [e["booking_date"] for e in entries]
    observed = {"start": min(days), "end": max(days)} if days else None
    return {"schema_version": "1.0-draft.1", "source_ref": "source-1",
            "identity_evidence": identity, "currency": currency,
            "coverage": {"declared": periods, "observed": observed},
            "transactions": entries, "record_count": count}


def parse_fixture(raw_mapping, data, expected):
    """Fixture-only context. Live previews must provide their own explicit currency."""
    hint = expected.get("currency") if isinstance(expected, dict) else None
    return parse(raw_mapping, data, currency_hint=hint)


def read(path, limit):
    require(not path.is_symlink() and path.is_file(), "regular_file_required")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, "size_limit")
    return data


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "invalid_arguments (see --help)\n")


def main():
    parser = _Parser(allow_abbrev=False)
    actions = parser.add_subparsers(required=True, dest="command")
    actions.add_parser("check").add_argument("directory", type=Path)
    preview = actions.add_parser("preview", allow_abbrev=False)
    preview.add_argument("directory", type=Path)
    preview.add_argument("--file", type=Path, required=True)
    preview.add_argument("--currency", help="Selected account currency, e.g. EUR")
    preview.add_argument("--show-facts", action="store_true", help="Print private statement facts to stdout")
    args = parser.parse_args()
    folder = args.directory
    require(not folder.is_symlink(), "directory")
    raw = read(folder / "mapping.json", 16384)
    m = mapping(raw)
    if args.command == "check":
        fixtures = folder / "fixtures"
        require(not fixtures.is_symlink(), "directory")
        data = read(fixtures / "sample.csv", 4 * 1024 * 1024)
        expected = json.loads(read(fixtures / "expected.json", 16 * 1024 * 1024), object_pairs_hook=unique)
        facts = parse_fixture(raw, data, expected)
        require(json.dumps(facts, sort_keys=True) == json.dumps(expected, sort_keys=True), "fixture_mismatch")
    else:
        facts = parse(raw, read(args.file, 4 * 1024 * 1024), currency_hint=args.currency)
        if args.show_facts:
            print(json.dumps(facts, indent=2))
            return
    print(json.dumps({"format": m["id"], "revision": m["revision"],
                      "mapping_sha256": sha256(raw).hexdigest(), "records": facts["record_count"],
                      "periods": len(facts["coverage"]["declared"]), "transactions": len(facts["transactions"])}))


if __name__ == "__main__":
    try:
        main()
    except Invalid as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, RecursionError):
        sys.exit("invalid_file")
