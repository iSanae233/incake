""



import csv
from io import BytesIO, TextIOWrapper
from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts.storage_values import ReadChangedError

_storage = FileReadStorage()
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from china_bean_importers.common import find_account_by_card_number, match_card_tail
from importers.wallet_evidence import WalletEvidence


def read(filepath, config, *, storage=None):
    out=[];started=False
    storage = storage or _storage
    try:
        blob = storage.read_blob(file_ref(filepath))
    except ReadChangedError:
        raise
    except OSError as exc:
        if exc.filename is not None:
            exc.filename = str(Path(filepath))
        raise
    with TextIOWrapper(BytesIO(blob.data), encoding="gb18030", newline="") as stream:
        for raw in csv.reader(stream):
            row=[v.strip() for v in raw]
            if len(row)<12:
                continue
            if row[:2]==["交易时间","交易分类"]:
                started=True;continue
            if not started or row[0].startswith("------"):
                continue
            stamp,category,payee,_account,narration,direction,value,method,status,serial=row[:10]
            tail=match_card_tail(method)
            funding=find_account_by_card_number(config,tail) if tail else None
            if not funding:
                continue
            refund="退款" in status or "退款" in narration
            closed=status=="交易关闭"
            if direction=="支出" or (closed and direction=="不计收支" and not refund):
                sign=-1
            elif direction=="收入" or (refund and direction in ("其他","不计收支")):
                sign=1
            else:
                continue
            try:
                when=datetime.fromisoformat(stamp);number=Decimal(value)
            except (ValueError,InvalidOperation):
                continue
            if not number.is_finite() or number<=0:
                continue
            out.append(WalletEvidence(source=Path(filepath).name,account=funding,
                wallet_account=config["importers"]["alipay"]["account"],date=when.date(),
                amount=number*sign,currency="CNY",payee=payee,narration=narration,
                serial=serial,time=when.time().isoformat(),kind="alipay_bill",
                settlement_state="refund" if refund else "closed_order" if closed else "funded"))
    if not storage.valid(blob.proof):
        raise ReadChangedError('Alipay CSV changed during parsing: ' + str(filepath))
    return tuple(out)
