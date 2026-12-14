""
from datetime import date
from decimal import Decimal
import sys

from ..core import data
from ..core.amount import Amount
from ..core.number import MISSING


def _quote(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _decimal(value):
    if value is MISSING:
        return ''
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError('A finite decimal amount is required')
    return format(value, 'f')


def _amount(value):
    return _decimal(value.number) + ' ' + (value.currency if value.currency is not MISSING else '')


def _cost(value):
    parts = []
    unit = getattr(value, 'number', getattr(value, 'number_per', None))
    total = getattr(value, 'number_total', None)
    amount = _decimal(unit) if isinstance(unit, Decimal) else ''
    if isinstance(total, Decimal):
        amount = f'{amount} # {_decimal(total)}'.strip()
    if amount:
        if isinstance(value.currency, str):
            amount += ' ' + value.currency
        parts.append(amount)
    if value.date:
        parts.append(value.date.isoformat())
    if value.label:
        parts.append(_quote(value.label))
    if getattr(value, 'merge', False):
        parts.append('*')
    return '{' + ', '.join(parts) + '}'


def _annotations(entry):
    return (['#' + s for s in sorted(entry.tags or ())] +
            ['^' + s for s in sorted(entry.links or ())])


def _literal(value):
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, Amount):
        return _amount(value)
    if isinstance(value, (date, Decimal)):
        return str(value)
    if value is None:
        return ''
    raise ValueError('Unsupported journal metadata type: ' + type(value).__name__)


def _header(entry):
    day = entry.date.isoformat()
    if isinstance(entry, data.Transaction):
        fields = []
        if entry.payee:
            fields.append(_quote(entry.payee))
        if entry.payee or entry.narration:
            fields.append(_quote(entry.narration or ''))
        return f'{day} {entry.flag} ' + ' '.join(fields + _annotations(entry))
    if isinstance(entry, data.Open):
        codes = ','.join(entry.currencies or ())
        booking = ' ' + _quote(entry.booking.value) if entry.booking else ''
        return f'{day} open {entry.account:<47} {codes}{booking}'.rstrip()
    if isinstance(entry, data.Close):
        return f'{day} close {entry.account}'
    if isinstance(entry, data.Balance):
        number = _decimal(entry.amount.number)
        if entry.tolerance is not None:
            number += ' ~ ' + _decimal(entry.tolerance)
        diff = '   ; Diff: ' + _amount(entry.diff_amount) if entry.diff_amount else ''
        return f'{day} balance {entry.account:<47} {number} {entry.amount.currency}{diff}'
    if isinstance(entry, data.Price):
        return f'{day} price {entry.currency:<22} {_amount(entry.amount):>22}'
    if isinstance(entry, data.Pad):
        return f'{day} pad {entry.account} {entry.source_account}'
    if isinstance(entry, data.Commodity):
        return f'{day} commodity {entry.currency}'
    if isinstance(entry, data.Document):
        return ' '.join([day, 'document', entry.account, _quote(entry.filename), *_annotations(entry)])
    if isinstance(entry, data.Note):
        return ' '.join([day, 'note', entry.account, _quote(entry.comment), *_annotations(entry)])
    if isinstance(entry, data.Event):
        return f'{day} event {_quote(entry.type)} {_quote(entry.description)}'
    if isinstance(entry, data.Query):
        return f'{day} query {_quote(entry.name)} {_quote(entry.query_string)}'
    if isinstance(entry, data.Custom):
        fields = [v if kind == '<AccountDummy>' else _literal(v) for v, kind in entry.values or ()]
        return ' '.join([day, 'custom', _quote(entry.type), *fields])
    raise TypeError('Unknown journal record: ' + type(entry).__name__)


class EntryPrinter:
    def __init__(self, dcontext=None, render_weight=False, min_width_account=None,
                 prefix=None, stringify_invalid_types=False, write_source=False):
        self.prefix = '  ' if prefix is None else prefix
        self.min_width = min_width_account or 0
        self.stringify = stringify_invalid_types
        self.write_source = write_source
        self.render_weight = render_weight
        self.dcontext = dcontext

    def metadata(self, meta, indent):
        for key, value in (meta or {}).items():
            if key in ('filename', 'lineno') or key.startswith('__') or isinstance(value, dict):
                continue
            try:
                rendered = _literal(value)
            except ValueError:
                if not self.stringify:
                    raise
                rendered = _quote(str(value))
            yield f'{indent}{key}: {rendered}'

    def postings(self, postings):
        # Align the currency column independently of cost and price annotations.
        rows = []
        for post in postings:
            label = (post.flag + ' ' if post.flag else '') + post.account
            number, detail = '', ''
            if isinstance(post.units, Amount):
                number = _decimal(post.units.number)
                if isinstance(post.units.currency, str):
                    detail = ' ' + post.units.currency
            if post.cost is not None:
                detail += ' ' + _cost(post.cost)
            if post.price is not None:
                detail += ' @ ' + _amount(post.price)
            rows.append((label, number, detail))
        account_width = max([self.min_width] + [len(row[0]) for row in rows])
        number_width = max((len(row[1]) for row in rows), default=0)
        rendered = [f'{self.prefix}{label:<{account_width}}  {number:>{number_width}}{detail}'.rstrip()
                    for label, number, detail in rows]
        show_weight = self.render_weight and any(p.cost or p.price for p in postings)
        if show_weight:
            from ..core.convert import get_weight
            width = max(map(len, rendered))
        for text, post in zip(rendered, postings):
            if show_weight:
                weight = _amount(get_weight(post)) if isinstance(post.units, Amount) else ''
                text = f'{text:<{width}}  ; {weight}'.rstrip()
            yield text
            yield from self.metadata(post.meta, self.prefix * 2)

    def __call__(self, entry):
        lines = []
        if self.write_source and entry.meta:
            lines.append(f"; source: {entry.meta.get('filename')}:{entry.meta.get('lineno')}:")
        lines.append(_header(entry))
        lines.extend(self.metadata(entry.meta, self.prefix))
        if isinstance(entry, data.Transaction):
            lines.extend(self.postings(entry.postings))
        return '\n'.join(lines) + '\n'


def format_entry(entry, dcontext=None, render_weights=False, prefix=None, write_source=False):
    return EntryPrinter(dcontext, render_weights, prefix=prefix, write_source=write_source)(entry)


def print_entries(entries, dcontext=None, render_weights=False, file=None, prefix=None, write_source=False):
    out = file if file is not None else sys.stdout
    printer = EntryPrinter(dcontext, render_weights, write_source=write_source)
    if prefix:
        out.write(prefix)
    last = None
    for entry in entries:
        if isinstance(entry, (data.Transaction, data.Commodity)) or (last and type(entry) != last):
            out.write('\n')
        out.write(printer(entry))
        last = type(entry)


def print_entry(entry, dcontext=None, render_weights=False, file=None, write_source=False):
    out = file if file is not None else sys.stdout
    out.write(format_entry(entry, dcontext, render_weights, write_source=write_source) + '\n')


def format_error(error):
    source = getattr(error, 'source', None) or {}
    msg = getattr(error, 'message', str(error))
    output = f"{source.get('filename', '<unknown>')}:{source.get('lineno', 0)}: {msg}\n"
    entry = getattr(error, 'entry', None)
    if entry:
        output += '\n'
        for e in (entry if isinstance(entry, list) else [entry]):
            output += ''.join('   ' + line + '\n' for line in format_entry(e).splitlines()) + '\n'
    return output


def print_errors(errors, file=None, prefix=None):
    out = file if file is not None else sys.stderr
    if prefix:
        out.write(prefix)
    for error in errors:
        out.write(format_error(error) + '\n')
