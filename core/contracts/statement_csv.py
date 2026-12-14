"""The generic statement format, shared by upload validation and extraction."""
import csv
import io

MARKER = "# ledger-demo v1"
REASSIGN = "无法核实结单所属账户。请先保留原件，移除这份文件后在正确的账户下重新上传。"
MISMATCH = "CSV 的交易或余额科目与所选账户不一致，请核对全部行后在正确的账户下重新上传。"


class StatementError(ValueError):
    pass


def rows(content):
    try:
        stream = io.StringIO(content.decode('utf-8'), newline='')
        if stream.readline().strip() != MARKER:
            return []
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields):
            raise StatementError('CSV 存在重复列名，请核对表头后重新上传。')
        return list(reader)
    except (UnicodeError, csv.Error):
        raise StatementError('无法读取通用 CSV，请检查格式和编码后重新上传。') from None


def cash_account(records):
    # Check all rows before month filtering, including next month's opening balance.
    accounts = {(r.get('account') or '').strip() for r in records
                if (r.get('type') or '').strip() in ('txn', 'bal')}
    if len(accounts) != 1 or '' in accounts:
        raise StatementError(MISMATCH)
    return accounts.pop()
