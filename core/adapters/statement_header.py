"""Narrow identity evidence available on some pre-receipt originals."""
import re


def debit_card_tail(provider, content):
    """Only a labelled BOC holder field above the table, never a payee or remark."""
    if provider != 'boc' or not content.startswith(b'%PDF-'):
        return None
    try:
        from core.adapters import statement_pdf
        with statement_pdf.open(stream=content, filetype='pdf') as document:
            if document.needs_pass or not document.page_count:
                return None
            text = document[0].get_text('text')
    except (ImportError, RuntimeError, ValueError):
        return None
    header, table, _ = re.sub(r'[ \t]', '', text).partition('记账日期')
    if not table or '客户姓名' not in header or '交易区间' not in header:
        return None
    fields = re.findall(r'^借记卡号[：:][0-9]{4,6}\*+([0-9]{4})$', header, re.MULTILINE)
    return fields[0] if len(fields) == 1 else None
