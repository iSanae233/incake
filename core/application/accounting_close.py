""
from decimal import Decimal

from core.journal.core.data import Transaction

from core.contracts.period import month_last_day


def ensure_close_ready(root, *, version_of, install_version, is_closed, list_months, read_ledger, exchange, install_if_safe=True, month=None):
    version=version_of(root)
    if version==2 and month is None:return
    closed=[m for m in list_months(root) if is_closed(root,m)]
    if version==2:closed=[m for m in closed if m<month]
    if closed:
        entries,_=read_ledger(root,tolerate_balance=True)
        targets=exchange.calculated_targets(root,closed,version=2,entries=entries)
        cfg=exchange.config_of(root)
        postings = [(e.date, p.units.number) for e in entries if isinstance(e, Transaction) and 'fx-auto' in e.tags
                    for p in e.postings if p.account == cfg['pnl'] and p.units]
        for m in closed:
            through = month_last_day(m)
            actual = -sum((number for day, number in postings if day <= through), Decimal(0))
            if actual!=targets[m]:
                if version==2:
                    raise ValueError(f'{m}的历史事实已变动，请先显式重出该月报表，再继续后月结账')
                raise ValueError('历史损益换算需先核对更正预览，再重出已结报表；旧版归档仍可查看，无须重建账本')
    # Fresh ledgers, or legacy roots whose old closed amounts are identical,
    # need no financial restatement. The explicit marker freezes future use.
    if version==1 and install_if_safe:install_version(root)
