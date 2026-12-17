"""Convert a local CSV format description into an incake mapping draft.

Only structural fields are consumed. No statement, source path, plugin, account
selection, rule, credential or configured action is evaluated or carried over.
"""
import argparse
import configparser
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import sys


# The selected config never supplies a reader or import location.
_READER = runpy.run_path(str(Path(__file__).resolve().with_name("check.py")))
_MAX_CONFIG = 256 * 1024
_FF_DATES = {
    "Y-m-d": "YMD", "d/m/Y": "DMY", "d.m.Y": "DMY_DOT", "d-m-Y": "DMY_DASH",
    "Ymd": "YMD_COMPACT", "m/d/Y": "MDY", "Y/m/d": "YMD_SLASH",
    "fr:d/m/Y": "DMY", "d/n/Y": "DMY_FLEX_MONTH", "j/m/Y": "DMY_FLEX_DAY",
    "n/j/Y": "MDY_FLEX", "m#d#Y": "MDY_SEP",
    "d/m/y": "DMY_YY_70", "d.m.y": "DMY_DOT_YY_70", "d M y": "D_MON_YY_70",
    "d M Y": "D_MON_Y", "M d, Y": "MON_D_COMMA_Y", "d M, Y": "D_MON_COMMA_Y",
    "Y-m-d H:i:s": "YMD_HMS", "Y-m-d H:i:s.v": "YMD_HMS_MS",
    "d/m/Y H:i": "DMY_HM", "H:i, d/m/Y": "HM_DMY", "m/d/Y g:i:s a": "MDY_HMS_12",
}
_YNAB_DATES = {
    "%Y-%m-%d": "YMD", "%d/%m/%Y": "DMY", "%d.%m.%Y": "DMY_DOT", "%d-%m-%Y": "DMY_DASH",
    "%Y%m%d": "YMD_COMPACT", "%m/%d/%Y": "MDY", "%Y/%m/%d": "YMD_SLASH",
    "%d/%m/%y": "DMY_YY_69", "%d.%m.%y": "DMY_DOT_YY_69", "%d %b %y": "D_MON_YY_69",
    "%d %b %Y": "D_MON_Y", "%d-%b-%Y": "D_MON_Y_DASH",
    "%Y.%m.%d": "YMD_DOT", "%Y.%m.%d.": "YMD_DOT_END",
    "%Y-%m-%d %H:%M:%S": "YMD_HMS", "%Y-%m-%d %H:%M:%S +0000": "YMD_HMS_UTC",
    "%d-%m-%Y / %H:%M": "DMY_DASH_HM",
}
# Roles that cannot select the user's account or settlement currency are
# retained in the layout width, never promoted to evidence or a posting.
_FF_ROLES = frozenset("""
    _ignore description date_book date_transaction date_process date_interest date_payment
    date_invoice amount amount_debit amount_credit external-id internal_reference
    account-iban account-number account-name account-bic currency-code currency-name
    opposing-name opposing-iban opposing-number opposing-bic note category-name
    tags-comma tags-space sepa_db sepa_ct_op sepa_ci sepa_ep
""".split())
_YNAB_ROLES = {"skip", "date", "payee", "memo", "inflow", "outflow", "running balance", "category"}


class ConversionError(ValueError):
    """Fixed codes, safe for a console without echoing the input."""


def _require(ok, code):
    if not ok:
        raise ConversionError(code)


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate_key")
    return result


def _invalid_constant(_):
    raise ConversionError("invalid_json")


def _json(text):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except ConversionError:
        raise
    except (ValueError, RecursionError):
        raise ConversionError("invalid_json") from None


def _one(roles, role, code):
    _require(roles.count(role) == 1, code)
    return roles.index(role)


def _firefly(text, identity_index, currency_name_is_code):
    source = _json(text)
    _require(type(source) is dict and type(source.get("version")) is int and source["version"] == 3,
             "firefly_version")
    _require(source.get("flow", "file") == "file" and source.get("content_type", "csv") == "csv",
             "csv_only")
    _require(type(source.get("headers")) is bool, "header_declaration")
    separators = {"comma": ",", "semicolon": ";", "tab": "\t"}
    delimiter, day = source.get("delimiter"), source.get("date")
    _require(isinstance(delimiter, str) and delimiter in separators, "delimiter")
    _require(isinstance(day, str) and day in _FF_DATES, "date_format")
    roles = source.get("roles")
    _require(type(roles) is list and 1 <= len(roles) <= 256 and
             all(type(role) is str and role in _FF_ROLES for role in roles), "firefly_roles")
    date_role = "date_book" if "date_book" in roles else "date_transaction"
    cols = {"booking_date": _one(roles, date_role, "date_column"),
            "description": _one(roles, "description", "description_column")}
    if "amount" in roles:
        _require("amount_debit" not in roles and "amount_credit" not in roles, "amount_columns")
        cols["delta"] = _one(roles, "amount", "amount_columns")
    else:
        cols["debit"] = _one(roles, "amount_debit", "amount_columns")
        cols["credit"] = _one(roles, "amount_credit", "amount_columns")
    if "external-id" in roles:
        cols["native_id"] = _one(roles, "external-id", "reference_column")
    ids = [i for i, role in enumerate(roles) if role in ("account-iban", "account-number")]
    _require(len(ids) <= 2, "too_many_identities")
    if identity_index is not None:
        _require(type(identity_index) is int and identity_index in ids, "identity_index")
    if len(ids) == 2:
        _require(identity_index is not None, "choose_identity_index")
        cols["identity"] = identity_index
        cols["identity_check"] = next(i for i in ids if i != identity_index)
    elif ids:
        cols["identity"] = ids[0]
    if "currency-name" in roles:
        _require("currency-code" not in roles, "currency_columns")
        _require(currency_name_is_code, "confirm_currency_name_is_code")
        cols["currency"] = _one(roles, "currency-name", "currency_columns")
    else:
        _require(not currency_name_is_code, "unexpected_currency_confirmation")
        if "currency-code" in roles:
            cols["currency"] = _one(roles, "currency-code", "currency_columns")
    return cols, len(roles), separators[delimiter], _FF_DATES[day], int(source["headers"]), 0, False


def _count(value):
    _require(re.fullmatch(r"[0-9]{1,2}", value), "row_count")
    return int(value)


def _bank2ynab(text, section, missing_date_format):
    _require(type(section) is str and section and section != "DEFAULT", "section_required")
    # Parse DEFAULT as an ordinary section. Only explicitly allowed format
    # defaults can apply. In particular, never invent roles for a section.
    cfg = configparser.ConfigParser(interpolation=None, strict=True, default_section="\x00")
    try:
        cfg.read_string(text)
    except (configparser.Error, ValueError, RecursionError):
        raise ConversionError("invalid_ini") from None
    _require(cfg.has_section(section), "unknown_section")
    spec = cfg[section]
    defaults = cfg["DEFAULT"] if cfg.has_section("DEFAULT") else {}

    def field(key, fallback=""):
        return spec.get(key, defaults.get(key, fallback))

    _require(field("Source Filename Extension", ".csv").lower() == ".csv", "csv_only")
    _require(not field("Plugin") and not field("Plugin Arguments"), "plugin_unsupported")
    _require(not field("Inflow or Outflow Indicator"), "direction_indicator")
    _require(field("Currency Conversion Factor", "1") == "1", "conversion_factor")
    day = spec.get("Date Format")
    if missing_date_format is not None:
        _require(not field("Date Format"), "unexpected_date_format")
        _require(isinstance(missing_date_format, str), "date_format")
        day = missing_date_format
    _require(day in _YNAB_DATES, "date_format")
    delim = field("Source CSV Delimiter", ",")
    _require(delim in (",", ";", r"\t"), "delimiter")
    count = _count(field("Header Rows", "1"))
    footer = _count(field("Footer Rows", "0"))
    roles = [field.strip().lower() for field in spec.get("Input Columns", "").split(",")]
    _require(1 <= len(roles) <= 256 and all(role in _YNAB_ROLES for role in roles), "bank2ynab_roles")
    descriptor = "payee" if roles.count("payee") == 1 else "memo"
    cols = {"booking_date": _one(roles, "date", "date_column"),
            "description": _one(roles, descriptor, "description_column")}
    debit, credit = roles.count("outflow"), roles.count("inflow")
    _require((debit, credit) in ((1, 0), (0, 1), (1, 1)), "amount_columns")
    if debit and credit:
        cols.update(debit=roles.index("outflow"), credit=roles.index("inflow"))
    else:
        cols["delta"] = roles.index("outflow" if debit else "inflow")
    return cols, len(roles), "\t" if delim == r"\t" else delim, _YNAB_DATES[day], count, footer, not credit


def convert(raw: bytes, *, source, format_id, header=None, section=None, product="deposit",
            revision=1, encoding="utf-8-sig", decimal=".", identity_index=None,
            currency_name_is_code=False, missing_date_format=None) -> dict:
    """Return a validated local draft. Column indexes are zero-based."""
    _require(type(raw) is bytes and 0 < len(raw) <= _MAX_CONFIG, "config_size")
    _require(type(currency_name_is_code) is bool, "currency_confirmation")
    _require(product in ("deposit", "credit_card"), "product")
    _require(type(format_id) is str and re.fullmatch("[a-z][a-z0-9-]{0,63}", format_id), "format_id")
    _require(type(revision) is int and 0 < revision < 2**31, "revision")
    _require(encoding in ("utf-8-sig", "utf-8", "cp1252") and decimal in (".", ","), "format_options")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ConversionError("config_encoding") from None
    _require("\x00" not in text, "invalid_config")
    if source == "firefly":
        _require(missing_date_format is None, "unexpected_date_format")
        _require(section is None, "unexpected_section")
        spec = _firefly(text, identity_index, currency_name_is_code)
    elif source == "bank2ynab":
        _require(identity_index is None and not currency_name_is_code, "unexpected_evidence_options")
        spec = _bank2ynab(text, section, missing_date_format)
    else:
        raise ConversionError("source")
    columns, width, delimiter, day, heads, footer, reverse = spec
    _require((heads > 0) == (header is not None), "header_required" if heads else "unexpected_header")
    if header is not None:
        _require(type(header) is list and len(header) == width and
                 all(type(h) is str and h.strip() and h.isprintable() and len(h) <= 256 for h in header)
                 and len(set(header)) == width, "invalid_header")
    skip = max(0, heads - 1)
    _require(skip <= 64 and footer <= 64, "row_count")
    output = dict(id=format_id, revision=revision, encoding=encoding, delimiter=delimiter,
                  date=day, decimal=decimal, columns=columns, product=product,
                  layout=dict(width=width, skip=skip, footer=footer, header=header, reverse=reverse))
    try:
        return _READER["mapping"](_encode(output))
    except ValueError:
        raise ConversionError("invalid_draft") from None


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostic echoes paths and unsupported inputs.
        self.exit(2, "invalid_arguments (see --help)\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", choices=("firefly", "bank2ynab"), required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--format-id", required=True)
    parser.add_argument("--section", help="Exact bank2ynab section name")
    parser.add_argument("--missing-date-format", help="Verified bank2ynab date pattern for an unset Date Format")
    parser.add_argument("--product", choices=("deposit", "credit_card"), required=True)
    headers = parser.add_mutually_exclusive_group()
    headers.add_argument("--header-json", help="Exact column names as a JSON list. Omit for headerless files.")
    headers.add_argument("--header-file", type=Path, help="Local JSON list of column names")
    parser.add_argument("--identity-index", type=int, help="Zero-based own account column")
    parser.add_argument("--currency-name-is-code", action="store_true",
                        help="Confirm that the currency-name field contains three-letter codes")
    parser.add_argument("--revision", type=int, default=1)
    parser.add_argument("--encoding", default="utf-8-sig")
    parser.add_argument("--decimal", default=".")
    parser.add_argument("--output", type=Path, help="Write only to a NEW mapping file")
    args = sys.argv[1:] if argv is None else argv
    flags = [arg.partition("=")[0] for arg in args if arg.startswith("--")]
    if len(set(flags)) != len(flags):
        parser.error("duplicate_option")
    args = parser.parse_args(args)
    try:
        header = None
        if args.header_json is not None or args.header_file is not None:
            text = (args.header_json if args.header_json is not None else
                    _READER["read"](args.header_file, 16384).decode("utf-8-sig"))
            _require(len(text) <= 16384, "header_size")
            header = _json(text)
            _require(type(header) is list, "invalid_header")
        data = convert(_READER["read"](args.config, _MAX_CONFIG), source=args.source,
                       format_id=args.format_id, header=header, section=args.section,
                       product=args.product, revision=args.revision, encoding=args.encoding,
                       decimal=args.decimal, identity_index=args.identity_index,
                       currency_name_is_code=args.currency_name_is_code, missing_date_format=args.missing_date_format)
        payload = _encode(data)
        if args.output is not None:
            with args.output.open("xb") as stream:
                stream.write(payload)
        print(json.dumps({"mapping_sha256": sha256(payload).hexdigest(), "width": data["layout"]["width"],
                          "written": args.output is not None}))
        return 0
    except ConversionError as exc:
        print(str(exc), file=sys.stderr)
    except FileExistsError:
        print("output_exists", file=sys.stderr)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("invalid_file", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
