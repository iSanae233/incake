"""Read one native bank statement in a short-lived process without a ledger.

Use the production readers and a synthetic destination. Neither the user's
credentials nor account paths, spending rules or upload filenames are inputs.
"""
from pathlib import Path
from datetime import date
import json
import re
import sys

if __name__ == '__main__':
    # -I excludes the current directory, the user site and PYTHONPATH.
    source = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(source), str(source / 'vendor' / 'china_bean_importers')]

from core.adapters import statement_pdf
from core.journal.core import data
from importers import boc_wrapped, hsbc_pdf, n26_pdf, za


_BOC_CARD = re.compile(r'^借记卡号[：:](?:[0-9]{4,6}\*+|[0-9]{15})([0-9]{4})$', re.MULTILINE)
_BOC_AMOUNT = re.compile(r'[-+]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?')


def _entry(day, amount, unit, text):
    if not amount.is_finite() or abs(amount) >= 10**15 or amount.as_tuple().exponent < -2:
        raise ValueError()
    # Descriptions can repeat full card numbers or IBANs.
    text = n26_pdf._safe_description(' '.join((text or '').split()))
    return dict(booking_date=day.isoformat(), account_delta=format(amount, 'f'),
                currency=unit, description=text[:500])


def _header(channel, doc):
    """Read only explicitly labelled holder fields before the transaction table."""
    text = doc[0].get_text('text')
    if channel == 'boc':
        header, sep, _ = re.sub(r'[ \t]', '', text).partition('记账日期')
        tails = _BOC_CARD.findall(header)
        if not sep or len(tails) != 1 or '客户姓名' not in header or '交易区间' not in header:
            raise ValueError()
        for page in list(doc)[1:]:
            before = re.sub(r'[ \t]', '', page.get_text('text')).partition('记账日期')[0]
            if '借记卡号' in before and _BOC_CARD.findall(before) != tails:
                raise ValueError()
        return {'tail': tails[0]}
    header = re.split(r'\b(?:Date|Deposit|Withdrawal|Details)\b', text, maxsplit=1)[0]
    fields = {}
    for label, value in re.findall(
            r'^(Account|Card)[ \t]+(?:No\.?|Number)[ \t]*[:：][ \t]*([0-9*X -]{4,24}[0-9]{4})[ \t]*$',
            header, re.I | re.M):
        key = 'transfer_tail' if channel == 'hsbc' and label.lower() == 'account' else 'tail'
        if label.lower() == 'card' and channel == 'za':
            continue
        if key in fields:
            raise ValueError()
        fields[key] = value[-4:]
    return fields


def _inspect(channel, path):
    with statement_pdf.open(path) as doc:
        if doc.needs_pass:
            return {'error': 'encrypted'}
        if channel == 'n26':
            result = n26_pdf.parse(path)
            digest, tail = result['identity']
            return dict(month=result['start'].isoformat()[:7], tail=tail, iban_digest=digest,
                        entries=[_entry(t['date'], t['amount'], 'EUR', t['payee']) for t in result['rows']],
                        closing={'EUR': str(result['closing'])}, opening={'EUR': str(result['opening'])})
        fields = _header(channel, doc)
    destination = 'Assets:Sample:Bank'
    if channel == 'boc':
        destination = 'Assets:CN:BOC:' + fields['tail']
    config = dict(_rules=[], detail_mappings=[], pdf_passwords=[],
                  unknown_expense_account='Expenses:Uncategorized',
                  unknown_income_account='Income:Uncategorized',
                  card_accounts={'Assets:CN': {'BOC': [fields.get('tail')]}},
                  importers=dict(za=dict(account=destination), hsbc_pdf=dict(account=destination),
                                 card_narration_whitelist=[], card_narration_blacklist=[]))
    reader = {'hsbc': hsbc_pdf, 'za': za, 'boc': boc_wrapped}[channel].Importer(config)
    if not reader.identify(path):
        raise ValueError()
    if channel == 'boc':
        # The legacy reader strips all commas and treats blank input as 0.
        # For a new registration, require the original cells and their order.
        for page in reader.doc:
            for table in page.find_tables().tables:
                columns, *body = table.extract()
                if (len(columns) != 12 or [v.replace('\n', '') for v in columns[:5]]
                        != ['记账日期', '记账时间', '币别', '金额', '余额']):
                    raise ValueError()
                for row in body:
                    if (len(row) != 12 or not _BOC_AMOUNT.fullmatch(row[3].strip())
                            or date.fromisoformat(row[0]).isoformat() != row[0]):
                        raise ValueError()
    entries, closing = [], {}
    for row in reader.extract(path):
        if isinstance(row, data.Transaction):
            cash = row.postings[0]
            if cash.account != destination:
                raise ValueError()
            if channel == 'boc' and not reader.start.date() <= row.date <= reader.end.date():
                raise ValueError()
            entries.append(_entry(row.date, cash.units.number, cash.units.currency, row.narration))
        elif isinstance(row, data.Balance):
            if row.account != destination or row.amount.currency in closing:
                raise ValueError()
            closing[row.amount.currency] = str(row.amount.number)
        else:
            raise ValueError()
    if not entries and not closing:
        raise ValueError()
    # A BOC export is user-windowed. HSBC's billing cycle need not start
    # on day one. ZA and HSBC supply a statement date in the document.
    month = None if channel == 'boc' else reader.end.isoformat()[:7]
    return dict(month=month, entries=entries, closing=closing, opening={}, **fields)


if __name__ == '__main__':
    try:
        reply = json.dumps(_inspect(sys.argv[1], sys.argv[2]), separators=(',', ':'))
        if len(reply) > 24 * 1024**2:
            raise ValueError()
    except Exception:
        # Parser exceptions can include entire rows. Never expose them.
        reply = '{"error":"invalid"}'
    sys.stdout.write(reply)
