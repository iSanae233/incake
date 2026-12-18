//! One module instance per request. The host supplies only the serialized request
//! in linear memory. No WASI, callbacks, dynamic code, clock or filesystem.
use base64::{engine::general_purpose::STANDARD, Engine};
use regex_lite::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};

mod dates {
    include!(env!("INCAKE_DATES"));
}
type Result<T> = std::result::Result<T, String>;
const MAX: usize = 6 * 1024 * 1024;
static mut INPUT: [u8; MAX] = [0; MAX];
#[no_mangle]
pub extern "C" fn input() -> *mut u8 {
    std::ptr::addr_of_mut!(INPUT).cast()
}
#[no_mangle]
pub extern "C" fn run(n: usize) -> *const u8 {
    if n > MAX {
        return std::ptr::null();
    }
    let data = unsafe { std::slice::from_raw_parts(input(), n) };
    let mut out = vec![0u8; 4];
    match dispatch(data) {
        Ok(result) => {
            out.extend_from_slice(b"{\"result\":");
            out.extend_from_slice(&result);
            out.push(b'}')
        }
        Err(e) => serde_json::to_writer(&mut out, &json!({"error":e})).unwrap(),
    }
    let size = out.len() - 4;
    if size > 32 * 1024 * 1024 - 100 {
        return std::ptr::null();
    }
    out[..4].copy_from_slice(&(size as u32).to_le_bytes());
    out.leak().as_ptr()
}

fn need(ok: bool, code: &str, row: usize) -> Result<()> {
    if ok {
        Ok(())
    } else if row == 0 {
        Err(code.into())
    } else {
        Err(format!("{code} (row {row})"))
    }
}
fn unit(s: &str) -> bool {
    s.len() == 3 && s.bytes().all(|b| b.is_ascii_uppercase())
}
fn printable(s: &str) -> bool {
    s.chars().all(|c| {
        c == ' '
            || (!c.is_whitespace()
                && !c.is_control()
                && !c.escape_debug().to_string().starts_with("\\u{"))
    })
}
fn product(s: &str) -> bool {
    matches!(s, "deposit" | "credit_card")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Layout {
    width: usize,
    skip: usize,
    footer: usize,
    reverse: bool,
    #[serde(default)]
    header: Option<Vec<String>>,
    #[serde(default)]
    has_header: Option<bool>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Mapping {
    id: String,
    revision: i32,
    encoding: String,
    delimiter: char,
    date: String,
    decimal: char,
    columns: BTreeMap<String, Value>,
    layout: Option<Layout>,
    product: Option<String>,
}
// Decode every object through a duplicate-key rejecting visitor, including columns.
struct Unique;
impl<'de> serde::de::Visitor<'de> for Unique {
    type Value = ();
    fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        f.write_str("mapping")
    }
    fn visit_map<A: serde::de::MapAccess<'de>>(
        self,
        mut a: A,
    ) -> std::result::Result<(), A::Error> {
        let mut seen = BTreeSet::new();
        while let Some(k) = a.next_key::<String>()? {
            if !seen.insert(k) {
                return Err(serde::de::Error::custom("duplicate"));
            }
            a.next_value::<Field>()?;
        }
        Ok(())
    }
    fn visit_seq<A: serde::de::SeqAccess<'de>>(
        self,
        mut a: A,
    ) -> std::result::Result<(), A::Error> {
        while a.next_element::<Field>()?.is_some() {}
        Ok(())
    }
    fn visit_str<E>(self, _: &str) -> std::result::Result<(), E> {
        Ok(())
    }
    fn visit_bool<E>(self, _: bool) -> std::result::Result<(), E> {
        Ok(())
    }
    fn visit_unit<E>(self) -> std::result::Result<(), E> {
        Ok(())
    }
    fn visit_u64<E>(self, _: u64) -> std::result::Result<(), E> {
        Ok(())
    }
    fn visit_i64<E>(self, _: i64) -> std::result::Result<(), E> {
        Ok(())
    }
}
struct Field;
impl<'de> Deserialize<'de> for Field {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        d.deserialize_any(Unique).map(|_| Field)
    }
}
impl Mapping {
    fn read(raw: &[u8], trial: bool) -> Result<Self> {
        need(raw.len() <= 16384, "mapping_size", 0)?;
        serde_json::from_slice::<Field>(raw).map_err(|_| "invalid_mapping_json")?;
        let v: Value = serde_json::from_slice(raw).map_err(|_| "invalid_mapping_json")?;
        need(
            v.get("layout") != Some(&Value::Null) && v.get("product") != Some(&Value::Null),
            "format_options",
            0,
        )?;
        let m: Mapping = serde_json::from_slice(raw).map_err(|_| "mapping_keys")?;
        need(
            Regex::new("^[a-z][a-z0-9-]{0,63}$")
                .unwrap()
                .is_match(&m.id),
            "format_id",
            0,
        )?;
        need(m.revision > 0, "revision", 0)?;
        need(
            matches!(m.encoding.as_str(), "cp1252" | "utf-8" | "utf-8-sig")
                && matches!(m.decimal, ',' | '.')
                && matches!(m.delimiter, ',' | ';' | '\t')
                && product(m.product.as_deref().unwrap_or("deposit"))
                && dates::pattern(&m.date).is_some(),
            "format_options",
            0,
        )?;
        let has = |k: &str| m.columns.contains_key(k);
        let mut used = BTreeSet::new();
        for (role, value) in &m.columns {
            need(
                matches!(
                    role.as_str(),
                    "booking_date"
                        | "description"
                        | "identity"
                        | "identity_check"
                        | "currency"
                        | "native_id"
                        | "delta"
                        | "debit"
                        | "credit"
                        | "start"
                        | "end"
                        | "opening"
                        | "closing"
                ) && used.insert(value.to_string()),
                "column_mapping",
                0,
            )?;
            if let Some(l) = &m.layout {
                need(
                    value.as_u64().is_some_and(|i| i < l.width as u64),
                    "column_index",
                    0,
                )?;
            } else {
                need(
                    value
                        .as_str()
                        .is_some_and(|s| !s.trim().is_empty() && s.chars().count() <= 128),
                    "column_names",
                    0,
                )?;
            }
        }
        need(
            has("booking_date")
                && has("description")
                && has("debit") == has("credit")
                && has("debit") != has("delta")
                && (has("currency") || m.product.is_some() || trial)
                && (!has("identity_check") || (has("identity") && m.layout.is_some()))
                && has("start") == has("end")
                && (has("start") || (!has("opening") && !has("closing"))),
            "column_mapping",
            0,
        )?;
        if let Some(l) = &m.layout {
            let obj = &v["layout"];
            need(
                (1..=256).contains(&l.width)
                    && l.skip <= 64
                    && l.footer <= 64
                    && l.has_header.is_some() == trial
                    && obj.get("header").is_some() != trial
                    && obj.get("has_header").is_some() == trial,
                "layout",
                0,
            )?;
            if let Some(h) = &l.header {
                validate_header(h, l.width)?
            }
            need(
                !l.reverse || (has("delta") && !has("opening") && !has("closing")),
                "direction",
                0,
            )?;
        } else {
            need(!trial, "layout", 0)?
        }
        Ok(m)
    }
    fn describe(&self) -> Value {
        let c = &self.columns;
        let mut unverified = false;
        if let Some(header) = self.layout.as_ref().and_then(|l| l.header.as_ref()) {
            for (i, text) in header.iter().enumerate() {
                let name: String = text
                    .to_lowercase()
                    .chars()
                    .filter(|c| !c.is_whitespace() && !matches!(c, '_' | '-'))
                    .collect();
                let matches = |k: &str| c.get(k).and_then(Value::as_u64) == Some(i as u64);
                unverified |= match name.as_str() {
                    "account" | "accountnumber" | "accountid" | "iban" | "账号" | "本方账号"
                    | "本方账户" | "卡号" => {
                        !matches("identity") && !matches("identity_check")
                    }
                    "currency" | "currencycode" | "settlementcurrency" | "accountcurrency"
                    | "币种" | "结算币种" | "账户币种" => !matches("currency"),
                    _ => false,
                };
            }
        }
        json!({"id":self.id,"revision":self.revision,"product":self.product.as_deref().unwrap_or("deposit"),
            "unverified_scope":unverified,"date_protocol":dates::pattern(&self.date).unwrap().1,
            "identity_required":c.contains_key("identity"),"currency_required":!c.contains_key("currency"),
            "secondary_identity":c.contains_key("identity_check"),"positional":self.layout.is_some()})
    }
}
fn validate_header(h: &[String], width: usize) -> Result<()> {
    need(
        h.len() == width
            && h.iter()
                .all(|s| !s.trim().is_empty() && s.chars().count() <= 256 && printable(s))
            && h.iter().collect::<BTreeSet<_>>().len() == width,
        "layout_header",
        0,
    )
}

fn dispatch(data: &[u8]) -> Result<Vec<u8>> {
    let (op, m, b, c, p): (String, String, String, Option<String>, Option<String>) =
        serde_json::from_slice(data).map_err(|_| "request")?;
    let raw = STANDARD.decode(m).map_err(|_| "mapping_size")?;
    let body = STANDARD.decode(b).map_err(|_| "input_size")?;
    need(body.len() <= 4194304, "input_size", 0)?;
    let currency = c.as_deref();
    need(currency.is_none_or(unit), "currency", 0)?;
    let manual = op == "manual";
    let inspect = op == "inspect";
    let trial = op == "trial" || inspect;
    if manual || trial {
        need(p.as_deref().is_some_and(product), "product", 0)?
    }
    let mapping = if manual {
        need(currency.is_some(), "currency", 0)?;
        Mapping::read(br#"{"id":"manual","revision":1,"encoding":"utf-8-sig","delimiter":",","date":"YMD","decimal":".","product":"deposit","columns":{"booking_date":0,"description":1,"delta":2},"layout":{"width":3,"skip":0,"footer":0,"reverse":false,"header":null}}"#,false)?
    } else {
        Mapping::read(&raw, trial)?
    };
    if op == "describe" {
        return Ok(serde_json::to_vec(&mapping.describe()).unwrap());
    }
    need(manual || trial || op == "statement", "request", 0)?;
    need(
        currency.is_some() || mapping.columns.contains_key("currency"),
        "currency_required",
        0,
    )?;
    parse(mapping, &body, currency, manual, inspect)
}

fn day(s: &str, pattern: &Regex, pivot: u32, row: usize) -> Result<String> {
    let err = || format!("date (row {row})");
    let c = pattern.captures(s).ok_or_else(err)?;
    let mut y = c["year"].parse::<u32>().map_err(|_| err())?;
    if c["year"].len() == 2 {
        y += if y < pivot { 2000 } else { 1900 };
    }
    let m = c["month"]
        .parse::<usize>()
        .ok()
        .or_else(|| {
            "jan feb mar apr may jun jul aug sep oct nov dec"
                .split_whitespace()
                .position(|m| m.eq_ignore_ascii_case(&c["month"]))
                .map(|i| i + 1)
        })
        .ok_or_else(err)?;
    let d = c["day"].parse::<u32>().map_err(|_| err())?;
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let days = [
        0,
        31,
        28 + u32::from(leap),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    need(y > 0 && m <= 12 && d > 0 && d <= days[m], "date", row)?;
    Ok(format!("{y:04}-{m:02}-{d:02}"))
}
fn money(s: &str, decimal: char, manual: bool, row: usize) -> Result<String> {
    let value = s.strip_prefix('-').unwrap_or(s);
    let (whole, frac) = value.split_once(decimal).unwrap_or((value, ""));
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    need(
        digits(whole)
            && (whole == "0" || !whole.starts_with('0'))
            && whole.len() <= if manual { 15 } else { 24 }
            && (whole == value || (digits(frac) && frac.len() <= if manual { 8 } else { 12 }))
            && (!manual || value.bytes().any(|b| matches!(b, b'1'..=b'9'))),
        "amount",
        row,
    )?;
    Ok(s.replace(decimal, "."))
}
fn decode<'a>(body: &'a [u8], encoding: &str, manual: bool) -> Result<Cow<'a, str>> {
    if encoding == "cp1252" {
        let mut s = String::with_capacity(body.len());
        const CP: [u16; 32] = [
            8364, 0, 8218, 402, 8222, 8230, 8224, 8225, 710, 8240, 352, 8249, 338, 0, 381, 0, 0,
            8216, 8217, 8220, 8221, 8226, 8211, 8212, 732, 8482, 353, 8250, 339, 0, 382, 376,
        ];
        for &b in body {
            if (128..160).contains(&b) {
                let cp = CP[(b - 128) as usize];
                need(cp != 0, "encoding", 0)?;
                s.push(char::from_u32(cp as u32).unwrap())
            } else {
                s.push(b as char)
            }
        }
        return Ok(Cow::Owned(s));
    }
    let b = if encoding == "utf-8-sig" {
        body.strip_prefix(&[239, 187, 191]).unwrap_or(body)
    } else {
        body
    };
    match std::str::from_utf8(b) {
        Ok(s) => Ok(Cow::Borrowed(s)),
        Err(e) if manual => {
            let prefix = &b[..e.valid_up_to()];
            let mut csv = Csv::new(std::str::from_utf8(prefix).unwrap(), ',');
            let mut row = 1;
            while let Ok(Some(_)) = csv.next(row) {
                if csv.eol {
                    row += 1
                }
            }
            Err(format!("encoding (row {row})"))
        }
        _ => Err("encoding".into()),
    }
}

// Parse logical rows directly, preserving embedded CR/LF and escaped quotes.
// Bound field and row allocations before collecting an untrusted record.
struct Csv<'a> {
    bytes: &'a [u8],
    sep: u8,
    eol: bool,
}
impl<'a> Csv<'a> {
    fn new(s: &'a str, sep: char) -> Self {
        Self {
            bytes: s.as_bytes(),
            sep: sep as u8,
            eol: false,
        }
    }
    fn next(&mut self, row: usize) -> Result<Option<Vec<String>>> {
        if self.bytes.is_empty() {
            return Ok(None);
        }
        self.eol = false;
        let mut cells = Vec::new();
        let mut pos = 0;
        let text = self.bytes;
        loop {
            let mut value = Vec::new();
            let quoted = text.get(pos) == Some(&b'"');
            if quoted {
                pos += 1
            }
            loop {
                if pos >= text.len() {
                    need(!quoted, "malformed_csv", row)?;
                    break;
                }
                let c = text[pos];
                if quoted && c == b'"' {
                    pos += 1;
                    if text.get(pos) != Some(&b'"') {
                        break;
                    }
                } else if !quoted && (c == self.sep || c == 10 || c == 13) {
                    break;
                }
                pos += 1;
                value.push(c);
            }
            let cell = String::from_utf8(value).map_err(|_| "encoding")?;
            need(cell.chars().count() <= 131072, "malformed_csv", row)?;
            need(cells.len() < 256, "column_count", row)?;
            cells.push(cell);
            if pos == text.len() {
                break;
            }
            let end = text[pos];
            pos += 1;
            if end == self.sep {
                continue;
            }
            need(end == 13 || end == 10, "malformed_csv", row)?;
            if end == 13 && text.get(pos) == Some(&10) {
                pos += 1
            }
            if pos <= 2 && matches!(text[0], 10 | 13) {
                cells.clear()
            }
            self.eol = true;
            break;
        }
        self.bytes = &text[pos..];
        Ok(Some(cells))
    }
}
#[derive(Serialize)]
struct Entry {
    row: usize,
    booking_date: String,
    description: String,
    native_id: Option<String>,
    account_delta: String,
}
#[derive(Serialize)]
struct Period {
    row: usize,
    start: String,
    end: String,
    opening: Option<String>,
    closing: Option<String>,
}
#[derive(Serialize)]
struct Range<'a> {
    start: &'a str,
    end: &'a str,
}
#[derive(Serialize)]
struct Coverage<'a> {
    declared: Vec<Period>,
    observed: Option<Range<'a>>,
}
#[derive(Serialize)]
struct Facts<'a> {
    schema_version: &'static str,
    source_ref: &'static str,
    identity_evidence: Option<String>,
    currency: String,
    coverage: Coverage<'a>,
    transactions: &'a [Entry],
    record_count: usize,
}
type Columns = BTreeMap<String, usize>;
fn margin(r: &[String], i: &Columns, pattern: &Regex, generic: &Regex, row: usize) -> Result<()> {
    for k in ["delta", "debit", "credit", "start", "end"] {
        if let Some(v) = i.get(k).and_then(|n| r.get(*n)) {
            need(!v.chars().any(char::is_numeric), "unexpected_record", row)?
        }
    }
    if let Some(s) = r.get(i["booking_date"]) {
        need(
            !pattern.is_match(s) && !generic.is_match(s),
            "unexpected_record",
            row,
        )?
    }
    Ok(())
}

fn parse(m: Mapping, body: &[u8], currency: Option<&str>, manual: bool, inspect: bool) -> Result<Vec<u8>> {
    let mut header = None;
    let source = decode(body, &m.encoding, manual)?;
    if !manual {
        need(!source.contains('\0'), "nul", 0)?
    }
    let mut csv = Csv::new(&source, m.delimiter);
    let pat = dates::pattern(&m.date).unwrap().0;
    let exact = Regex::new(&format!("^(?:{pat})$")).unwrap();
    let search = Regex::new(pat).unwrap();
    let pivot = if m.date.ends_with("_69") { 69 } else { 70 };
    let generic = Regex::new(r"[0-9]{1,4}[./-][0-9]{1,2}[./-][0-9]{1,4}|[0-9]{8}").unwrap();
    let mut index = Columns::new();
    let mut row = 1;
    let (width, footer, reverse) = if let Some(l) = &m.layout {
        for (k, v) in &m.columns {
            index.insert(k.clone(), v.as_u64().unwrap() as usize);
        }
        for _ in 0..l.skip {
            let r = csv.next(row)?.ok_or("missing_preamble")?;
            margin(&r, &index, &search, &generic, row)?;
            row += 1
        }
        if manual || l.header.is_some() || l.has_header == Some(true) {
            let names = csv
                .next(row)?
                .ok_or(if manual { "empty" } else { "header" })?;
            if manual {
                need(!names.iter().any(|x| x.contains('\0')), "nul", row)?;
                need(
                    names == ["Date", "Description", "Amount"] || names == ["日期", "摘要", "金额"],
                    "header",
                    row,
                )?;
            } else if let Some(expected) = &l.header {
                need(names == *expected, "header", 0)?
            } else {
                need(names.len() == l.width, "column_count", 0)?;
                let date = &names[index["booking_date"]];
                need(
                    !search.is_match(date) && !generic.is_match(date),
                    "unexpected_record",
                    row,
                )?;
                for k in ["delta", "credit", "debit"] {
                    if let Some(i) = index.get(k) {
                        let label = names[*i].trim();
                        need(
                            !label.is_empty()
                                && !label.chars().all(|c| "+−0123456789.,() -".contains(c)),
                            "header",
                            0,
                        )?
                    }
                }
                validate_header(&names, l.width)?;
                if inspect {
                    header = Some(names);
                }
            }
            row += 1;
        }
        (l.width, l.footer, l.reverse)
    } else {
        let h = csv.next(row)?.ok_or("header")?;
        need(h.len() == m.columns.len(), "header", 0)?;
        for (k, v) in &m.columns {
            index.insert(
                k.clone(),
                h.iter()
                    .position(|a| a == v.as_str().unwrap())
                    .ok_or("header")?,
            );
        }
        row += 1;
        (h.len(), 0, false)
    };
    let mut pending = std::collections::VecDeque::new();
    let mut entries = Vec::new();
    let mut periods = Vec::new();
    let mut scope = None;
    let mut count = 0;
    while let Some(cells) = csv.next(row)? {
        pending.push_back((row, cells));
        row += 1;
        if pending.len() <= footer {
            continue;
        }
        let (row, r) = pending.pop_front().unwrap();
        count += 1;
        need(count <= 50000, "record_limit", row)?;
        if manual {
            need(!r.iter().any(|x| x.contains('\0')), "nul", row)?
        }
        need(r.len() == width, "column_count", row)?;
        let get = |k: &str| index.get(k).map(|i| r[*i].as_str());
        let val = |k: &str| get(k).unwrap_or("");
        let account = get("identity");
        let other = get("identity_check");
        for a in [account, other].into_iter().flatten() {
            need(
                !a.is_empty() && a.trim() == a && a.chars().count() <= 256 && printable(a),
                "identity",
                row,
            )?;
        }
        let u = get("currency").or(currency).ok_or("currency_required")?;
        need(unit(u), "currency", row)?;
        let current = (
            account.map(str::to_owned),
            other.map(str::to_owned),
            u.to_owned(),
        );
        if let Some(s) = &scope {
            need(*s == current, "mixed_scope", row)?
        } else {
            scope = Some(current)
        }
        need(currency.is_none_or(|c| c == u), "currency", row)?;
        let date = |name| day(val(name), &exact, pivot, row);
        let amount = |name| money(val(name), m.decimal, manual, row);
        if !val("start").is_empty() || !val("end").is_empty() {
            need(periods.len() < 512, "period_limit", row)?;
            need(
                [
                    "booking_date",
                    "description",
                    "native_id",
                    "delta",
                    "debit",
                    "credit",
                ]
                .iter()
                .all(|k| val(k).is_empty()),
                "mixed_row",
                row,
            )?;
            let start = date("start")?;
            let end = date("end")?;
            need(start <= end, "period_order", row)?;
            let balance = |k| {
                if val(k).is_empty() {
                    Ok(None)
                } else {
                    amount(k).map(Some)
                }
            };
            periods.push(Period {
                row,
                start,
                end,
                opening: balance("opening")?,
                closing: balance("closing")?,
            });
            continue;
        }
        need(
            val("opening").is_empty() && val("closing").is_empty(),
            "misplaced_balance",
            row,
        )?;
        let booking_date = date("booking_date")?;
        let description = val("description");
        if manual {
            need(
                !description.trim().is_empty() && description.chars().count() <= 4096,
                "description",
                row,
            )?
        }
        let delta = if index.contains_key("delta") {
            let mut v = amount("delta")?;
            if reverse {
                if v.starts_with('-') {
                    v.remove(0);
                } else {
                    v.insert(0, '-')
                }
            }
            v
        } else {
            let debit = !val("debit").is_empty();
            need(debit == val("credit").is_empty(), "direction", row)?;
            let mut v = amount(if debit { "debit" } else { "credit" })?;
            need(!v.starts_with('-'), "direction", row)?;
            if debit {
                v.insert(0, '-')
            }
            v
        };
        need(
            description.chars().count() <= 4096 && val("native_id").chars().count() <= 256,
            "text_limit",
            row,
        )?;
        entries.push(Entry {
            row,
            booking_date,
            description: description.into(),
            native_id: get("native_id")
                .filter(|s| !s.is_empty())
                .map(str::to_owned),
            account_delta: delta,
        });
    }
    need(pending.len() == footer, "missing_footer", 0)?;
    for (row, cells) in pending {
        margin(&cells, &index, &search, &generic, row)?
    }
    let (identity_evidence, _, currency) = scope.ok_or(if manual {
        "empty"
    } else {
        "empty_or_unaccounted"
    })?;
    // The trusted host repeats calendar validation and reconciles exact decimal
    // period totals on every response in csv_facts.validate before any use.
    let days = entries.iter().map(|e| e.booking_date.as_str());
    let observed = days.clone().min().map(|start| Range {
        start,
        end: days.max().unwrap(),
    });
    let facts = Facts {
        schema_version: "1.0-draft.1",
        source_ref: "source-1",
        identity_evidence,
        currency,
        coverage: Coverage {
            declared: periods,
            observed,
        },
        transactions: &entries,
        record_count: count,
    };
    if inspect {
        #[derive(Serialize)]
        struct Inspected<'a> {
            header: Option<Vec<String>>,
            facts: Facts<'a>,
        }
        return serde_json::to_vec(&Inspected { header, facts }).map_err(|_| "response".into());
    }
    serde_json::to_vec(&facts).map_err(|_| "response".into())
}
