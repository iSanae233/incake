"""Calendar selection for daily read views, independent of monthly close state."""
from datetime import date,timedelta
import re

from core.journal.core.data import Transaction


class PeriodError(ValueError):
    def __init__(self,detail,field):
        super().__init__(detail);self.field=field


def day(value,field):
    try:
        if not isinstance(value,str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):raise ValueError
        return date.fromisoformat(value)
    except ValueError:raise PeriodError('请选择有效的日期（YYYY-MM-DD）',field) from None


def select(entries,args,today):
    # Generated opening-pad transactions are real ledger opening balances;
    # they bound the history without becoming daily income or cash-feed rows.
    dates=sorted(e.date for e in entries if isinstance(e,Transaction) and e.date<=today)
    bounds=dict(first=dates[0].isoformat() if dates else None,last=dates[-1].isoformat() if dates else None)
    lo,hi=args.get('date_from'),args.get('date_to');mode=args.get('period')
    if mode is not None and mode!='all':raise PeriodError('不支持的期间选择','period')
    if mode and (lo is not None or hi is not None):raise PeriodError('全部时间与明确日期不能同时选择','period')
    if (lo is None)!=(hi is None):raise PeriodError('请同时选择开始和结束日期','date_from' if lo is None else 'date_to')
    if lo is not None:
        start,end=day(lo,'date_from'),day(hi,'date_to');selected='dates'
        if start>end:raise PeriodError('结束日期不能早于开始日期','date_to')
        if start>today or end>today:raise PeriodError('日期不能晚于今天','date_to' if end>today else 'date_from')
    elif dates:
        selected='all' if mode else 'default';end=dates[-1]
        if mode:start=dates[0]
        else:
            start=end.replace(day=1)
            next_month=date(end.year+1,1,1) if end.month==12 else date(end.year,end.month+1,1)
            end=min(today,next_month-timedelta(days=1))
    else:
        start=end=None;selected='all' if mode else 'default'
    days=(end-start).days+1 if start is not None else 0
    active=bool(start is not None and any(start<=d<=end for d in dates))
    label=(start.isoformat()+' 至 '+end.isoformat()) if start else '暂无已记账数据'
    return dict(mode=selected,**{'from':start.isoformat() if start else None,'to':end.isoformat() if end else None},
                days=days,label=label,today=today.isoformat(),empty=not active,has_activity=active,data_bounds=bounds)
