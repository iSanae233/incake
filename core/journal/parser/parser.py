"""Read the text journals emitted by incake, without booking or executing directives.

The tokenizer preserves physical lines. Each malformed record is discarded as
a unit; its remaining legs cannot become postings of the preceding record.
"""
from datetime import date
from decimal import Decimal
from os import fspath, path
from pathlib import Path
import re
import textwrap
from typing import NamedTuple

from ..core import data
from ..core.amount import Amount
from ..core.number import MISSING
from .options import defaults, set_option


class ParserError(NamedTuple):
    source: dict
    message: str
    entry: object = None


class ValueType(NamedTuple):
    value: object
    dtype: object


_DATE = re.compile(r'[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}')
_NUMBER = re.compile(r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?')
_CURRENCY = re.compile(r"[A-Z](?:[A-Z0-9_.'-]*[A-Z0-9])?")
_ACCOUNT = re.compile(r'[A-Z][A-Za-z0-9-]*(?::[A-Z0-9][A-Za-z0-9-]*)+')
_KEY = re.compile(r'[a-z][a-zA-Z0-9_-]+:')
_FLAG = re.compile(r'[A-Z*!&#?%]')
_TOKEN = re.compile('|'.join((
    r'"(?:[^"\\]|\\.)*"',
    _DATE.pattern, _ACCOUNT.pattern, _KEY.pattern, _CURRENCY.pattern,
    _NUMBER.pattern, r'[a-z][a-z_]*', r'[#^][\w./:-]+', r'@@|\{\{|\}\}',
    r'[!&#?%@(){}|,*+/~-]'
)), re.DOTALL)
_UNESCAPE = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f'}
_OPERATORS = {'+': 1, '-': 1, '*': 2, '/': 2}


def _day(token):
    if not _DATE.fullmatch(token):
        raise ValueError('Expected a journal date')
    return date(*map(int, token.replace('/', '-').split('-')))


def _records(source, first, limit):
    """Yield (source line, indent, logical text), preserving embedded newlines."""
    pending = []
    for lineno, line in enumerate(source.replace('\r\n', '\n').replace('\r', '\n').split('\n'), first):
        if not pending:
            start = lineno
            indent = line.startswith((' ', '\t'))
            if not indent and line.startswith(('*', '!', '%', '&', '?', '# ')):
                yield start, False, ''
                continue
        quoted = bool(pending)
        if '"' in line or ';' in line or quoted:
            skip = False
            for i, char in enumerate(line):
                if skip:
                    skip = False
                elif quoted and char == '\\':
                    skip = True
                elif char == '"':
                    quoted = not quoted
                elif char == ';' and not quoted:
                    line = line[:i]
                    break
        if quoted and len(pending) < limit:
            pending.append(line)
            continue
        if pending:
            line = '\n'.join([*pending, line])
            pending.clear()
        yield start, indent, line.strip(' \t')
    if pending:
        yield start, indent, '\n'.join(pending)


class _Line:
    def __init__(self, text, options):
        self.tokens = []
        self.options = options
        self.index = 0
        offset = 0
        while offset < len(text):
            if text[offset] in ' \t':
                offset += 1
                continue
            match = _TOKEN.match(text, offset)
            if not match:
                raise ValueError('Invalid journal token')
            self.tokens.append(match[0])
            offset = match.end()

    @property
    def current(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else ''

    def take(self):
        token = self.current
        if not token:
            raise ValueError('Unexpected end of journal line')
        self.index += 1
        return token

    def accept(self, token):
        if self.current != token:
            return False
        self.index += 1
        return True

    def expect(self, token):
        if not self.accept(token):
            raise ValueError(f'Expected {token}')

    def finish(self):
        if self.current:
            raise ValueError('Unexpected text at end of journal line')

    def quoted(self):
        token = self.take()
        if not token.startswith('"'):
            raise ValueError('Expected a quoted string')
        return re.sub(r'\\(.)', lambda m: _UNESCAPE.get(m[1], m[1]), token[1:-1], flags=re.DOTALL)

    def account(self):
        token = self.take()
        root = token.split(':', 1)[0]
        if not _ACCOUNT.fullmatch(token) or not any(
            root == self.options['name_' + group]
            for group in ('assets', 'liabilities', 'equity', 'income', 'expenses')
        ):
            raise ValueError('Invalid account name')
        return token

    def currency(self):
        token = self.take()
        if not _CURRENCY.fullmatch(token):
            raise ValueError('Invalid commodity symbol')
        return token

    def starts_number(self):
        return self.current in ('+', '-', '(') or bool(_NUMBER.fullmatch(self.current))

    def number(self, minimum=1, depth=0):
        """A small decimal expression evaluator with no Python names or calls."""
        if depth > 64:
            raise ValueError('Journal number expression is nested too deeply')
        if self.accept('('):
            result = self.number(depth=depth + 1)
            self.expect(')')
        elif self.accept('-'):
            result = -self.number(3, depth + 1)
        elif self.accept('+'):
            result = self.number(3, depth + 1)
        else:
            raw = self.take()
            if not _NUMBER.fullmatch(raw):
                raise ValueError('Expected a decimal number')
            result = Decimal(raw.replace(',', ''))
        while (prec := _OPERATORS.get(self.current, 0)) >= minimum:
            op = self.take()
            right = self.number(prec + 1, depth + 1)
            if op == '+':
                result += right
            elif op == '-':
                result -= right
            elif op == '*':
                result *= right
            else:
                result /= right
        if not result.is_finite():
            raise ValueError('Non-finite journal amount')
        return result

    def incomplete_amount(self):
        number = self.number() if self.starts_number() else MISSING
        currency = self.currency() if _CURRENCY.fullmatch(self.current) else MISSING
        return Amount(number, currency)

    def literal(self):
        token = self.current
        if token.startswith('"'):
            return ValueType(self.quoted(), str)
        if self.accept('TRUE'):
            return ValueType(True, bool)
        if self.accept('FALSE'):
            return ValueType(False, bool)
        if self.accept('NULL'):
            return ValueType(None, type(None))
        if _DATE.fullmatch(token):
            return ValueType(_day(self.take()), date)
        if _ACCOUNT.fullmatch(token):
            return ValueType(self.account(), '<AccountDummy>')
        if self.starts_number():
            n = self.number()
            if self.current not in ('TRUE', 'FALSE', 'NULL') and _CURRENCY.fullmatch(self.current):
                return ValueType(Amount(n, self.currency()), Amount)
            return ValueType(n, Decimal)
        if token.startswith('#'):
            return ValueType(self.take()[1:], str)
        return ValueType(self.currency(), str)

    def annotations(self, tags=(), links=()):
        tags, links = set(tags), set(links)
        while self.current:
            token = self.take()
            if len(token) < 2 or token[0] not in '#^':
                raise ValueError('Expected a tag or link')
            (tags if token[0] == '#' else links).add(token[1:])
        return frozenset(tags), frozenset(links)

    def cost(self):
        total = self.take() == '{{'
        stop = '}}' if total else '}'
        per = currency = MISSING
        lump = day = label = None
        seen_amount = False
        while not self.accept(stop):
            if _DATE.fullmatch(self.current):
                if day is not None:
                    raise ValueError('Duplicate lot date')
                day = _day(self.take())
            elif self.current.startswith('"'):
                if label is not None:
                    raise ValueError('Duplicate lot label')
                label = self.quoted()
            elif self.current == '*':
                raise ValueError('Cost merging is unsupported')
            else:
                if seen_amount:
                    raise ValueError('Multiple lot amounts')
                seen_amount = True
                before = self.index
                if self.starts_number():
                    per = self.number()
                if self.accept('#'):
                    if total:
                        raise ValueError('Mixed total and per-unit costs')
                    lump = self.number()
                if _CURRENCY.fullmatch(self.current):
                    currency = self.currency()
                if self.index == before:
                    raise ValueError('Expected a cost component')
                if total:
                    per, lump = Decimal(0), per
            if not self.accept(','):
                self.expect(stop)
                break
        return data.CostSpec(per, lump, currency, day, label, False)

    def posting(self, meta):
        flag = self.take() if _FLAG.fullmatch(self.current) else None
        account = self.account()
        units = self.incomplete_amount() if self.current else MISSING
        cost = self.cost() if self.current in ('{', '{{') else None
        price = None
        if self.current in ('@', '@@'):
            total = self.take() == '@@'
            price = self.incomplete_amount()
            if price.number is not MISSING and price.number < 0:
                raise ValueError('Negative prices are not allowed')
            if total:
                if units.number is MISSING or price.number is MISSING:
                    raise ValueError('Total price requires a quantity and a number')
                price = Amount(price.number / abs(units.number) if units.number else Decimal(0), price.currency)
            if (cost and cost.currency is not MISSING and price.currency is not MISSING
                    and cost.currency != price.currency):
                raise ValueError('Cost and price currencies must match')
        self.finish()
        return data.Posting(account, units, cost, price, flag, meta)

    def directive(self, meta, tags):
        day, kind = _day(self.take()), self.take()
        if kind == 'txn' or _FLAG.fullmatch(kind):
            fields = []
            while self.current.startswith('"'):
                fields.append(self.quoted())
                if self.options['allow_pipe_separator']:
                    self.accept('|')
            if len(fields) > 2:
                raise ValueError('Too many transaction descriptions')
            payee = fields[0] if len(fields) == 2 else None
            narration = fields[-1] if fields else ''
            return data.Transaction(meta, day, '*' if kind == 'txn' else kind, payee, narration,
                                    *self.annotations(tags), [])
        if kind == 'open':
            account = self.account()
            currencies = []
            if _CURRENCY.fullmatch(self.current):
                currencies.append(self.currency())
                while self.accept(','):
                    currencies.append(self.currency())
            booking = data.Booking(self.quoted()) if self.current else None
            return data.Open(meta, day, account, currencies or None, booking)
        if kind == 'close':
            return data.Close(meta, day, self.account())
        if kind == 'pad':
            return data.Pad(meta, day, self.account(), self.account())
        if kind == 'commodity':
            return data.Commodity(meta, day, self.currency())
        if kind == 'price':
            return data.Price(meta, day, self.currency(), Amount(self.number(), self.currency()))
        if kind == 'balance':
            account, number = self.account(), self.number()
            tolerance = self.number() if self.accept('~') else None
            return data.Balance(meta, day, account, Amount(number, self.currency()), tolerance, None)
        if kind == 'note':
            return data.Note(meta, day, self.account(), self.quoted(), *self.annotations(tags))
        if kind == 'document':
            account, filename = self.account(), self.quoted()
            resolved = path.abspath(path.join(path.dirname(meta['filename']), filename))
            return data.Document(meta, day, account, resolved, *self.annotations(tags))
        if kind == 'event':
            return data.Event(meta, day, self.quoted(), self.quoted())
        if kind == 'query':
            return data.Query(meta, day, self.quoted(), self.quoted())
        if kind == 'custom':
            label = self.quoted()
            values = []
            while self.current:
                values.append(self.literal())
            return data.Custom(meta, day, label, values)
        raise ValueError('Unsupported journal directive')


def _declaration(line, options, tags, inherited):
    kind = line.take()
    if kind == 'option':
        key, value = line.quoted(), line.quoted()
        line.finish()
        set_option(options, key, value)
    elif kind == 'include':
        filename = line.quoted()
        line.finish()
        options['include'].append(filename)
    elif kind == 'plugin':
        name = line.quoted()
        config = line.quoted() if line.current else None
        line.finish()
        options['plugin'].append((name, config))
    elif kind in ('pushtag', 'poptag'):
        tag = line.take()
        line.finish()
        if not tag.startswith('#') or len(tag) == 1:
            raise ValueError('Expected tag')
        if kind == 'pushtag':
            tags.append(tag[1:])
        else:
            tags.remove(tag[1:])
    elif kind in ('pushmeta', 'popmeta'):
        key = line.take()
        if not _KEY.fullmatch(key):
            raise ValueError('Expected metadata key')
        key = key[:-1]
        if kind == 'pushmeta':
            value = line.literal().value if line.current else None
            line.finish()
            inherited.setdefault(key, []).append(value)
        else:
            line.finish()
            if not inherited.get(key):
                raise ValueError('Unmatched popmeta')
            inherited[key].pop()
    else:
        raise ValueError('Expected date or declaration')


def _continuation(entry, line, meta):
    txn = isinstance(entry, data.Transaction)
    if _KEY.fullmatch(line.current):
        key = line.take()[:-1]
        target = entry.postings[-1].meta if txn and entry.postings else entry.meta
        if key in target:
            raise ValueError('Duplicate metadata key')
        value = line.literal().value if line.current else None
        line.finish()
        target[key] = value
    elif txn and line.current.startswith(('#', '^')) and len(line.current) > 1:
        if entry.postings:
            raise ValueError('Annotations must precede postings')
        tags, links = line.annotations(entry.tags, entry.links)
        return entry._replace(tags=tags, links=links)
    elif txn:
        entry.postings.append(line.posting(meta))
    else:
        raise ValueError('Posting outside a transaction')
    return entry


def parse_string(string='', report_filename=None, dedent=False, *, report_firstline=1,
                 encoding=None, debug=False):
    filename = fspath(report_filename) if report_filename is not None else '<string>'
    options = defaults(filename)
    errors, entries, tags, inherited = [], [], [], {}
    if isinstance(string, bytes):
        try:
            string = string.decode(encoding or 'utf-8')
        except UnicodeError:
            return [], [ParserError(data.new_metadata(filename, report_firstline), 'Invalid encoding')], options
    if dedent:
        string = textwrap.dedent(string)
    entry = None
    broken = False
    source = string.removeprefix('\ufeff')
    for number, indented, text in _records(source, report_firstline, options['long_string_maxlines']):
        if not indented:
            if entry is not None:
                entries.append(entry)
                entry = None
            broken = False
        if not text or broken:
            continue
        meta = data.new_metadata(filename, number)
        try:
            if '\x00' in text:
                raise ValueError('NUL in journal input')
            line = _Line(text, options)
            if indented:
                if entry is None:
                    raise ValueError('Unexpected indentation')
                entry = _continuation(entry, line, meta)
            elif _DATE.fullmatch(line.current):
                meta.update({key: stack[-1] for key, stack in inherited.items() if stack})
                entry = line.directive(meta, tags)
                line.finish()
            else:
                _declaration(line, options, tags, inherited)
        except (ValueError, ArithmeticError, OverflowError) as exc:
            errors.append(ParserError(meta, f'syntax error: {exc}'))
            entry = None
            broken = True
    if entry is not None:
        entries.append(entry)
    if tags or any(inherited.values()):
        errors.append(ParserError(data.new_metadata(filename, report_firstline), 'Unclosed pushed tag or metadata'))
    return data.sorted(entries), errors, options


def parse_file(file, report_filename=None, report_firstline=1, encoding=None, debug=False):
    if hasattr(file, 'read'):
        source = file.read()
        name = getattr(file, 'name', '<file>')
    else:
        name = fspath(file)
        source = Path(name).read_bytes()
    return parse_string(source, report_filename=report_filename or str(name),
                        report_firstline=report_firstline, encoding=encoding, debug=debug)
