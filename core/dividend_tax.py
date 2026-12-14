"""Dividend tax facts and accounting projection entry points."""
from datetime import date
from pathlib import Path
import hashlib
import json

from core.adapters.dividend_tax_file import read_claims
from core.contracts.dividend_tax import DIVIDEND_TAX_FILE as PATH
from core.domain.dividend_withholding import ASSET, CASH, EXPENSE, LEGACY, VERSION, normalize, standalone, validate_claims


def load(root):
    return validate_claims(read_claims(root))


def input_dependencies(root,month):
    path=Path(root)/PATH
    if not path.is_file():return {}
    start=date.fromisoformat(month+'-01')
    end=date(start.year+(start.month==12),start.month%12+1,1).isoformat()
    claims=[r for r in load(root).get('claims',[]) if r['valid_from']<end and r['valid_to']>start.isoformat()]
    value=json.dumps(claims,sort_keys=True,ensure_ascii=False).encode('utf-8')
    return {'@dividend_tax/'+PATH:hashlib.sha256(value).hexdigest()} if claims else {}
