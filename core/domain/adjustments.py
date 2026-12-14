"""Construct a balanced adjustment from already approved decimal lines."""
from datetime import date
from decimal import Decimal
import json

from core.journal.core import amount, data


def adjustment_transaction(value,aid,cid,recorded):
    postings=[data.Posting(line['account'],amount.Amount(
        Decimal(line['debit']) if line['debit'] else -Decimal(line['credit']),line['currency']),None,None,None,None)
        for line in value['lines']]
    meta=dict(adjustment_id=aid,correction_id=cid,recorded_at=recorded)
    if value.get('related_original'):meta['related_original']=json.dumps(value['related_original'],ensure_ascii=False,sort_keys=True)
    return data.Transaction(meta,date.fromisoformat(value['date']),'*',None,value['narration'],
                            frozenset({'adjustment'}),frozenset(),postings)
