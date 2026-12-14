"""Read Wise original-currency facts without loading refund or source commands."""
import hashlib
from pathlib import Path
import yaml

from core.contracts.source_formats import WISE_ORIGINAL_CURRENCY_PATH as RELATIVE_PATH


def load(root, month=None):
    from core import read_context
    path = Path(root)/RELATIVE_PATH
    if not path.is_file():
        return {"version":1,"records":[],"activities":[],"coverage":[]}
    doc = read_context.fresh_optional_yaml(path)
    if (not isinstance(doc,dict) or doc.get("version") != 1
            or not isinstance(doc.get("records"),list)):
        raise ValueError("Wise 原币旁证格式无效，请核对来源后重新识别")
    for kind in ("records","activities","coverage"):
        rows=doc.get(kind,[])
        if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
            raise ValueError("Wise 原币旁证格式无效，请核对来源后重新识别")
    return {"version":1, **{kind:[dict(row) for row in doc.get(kind) or []
        if month is None or str(row.get("observed_in_month") or "9999-99") <= month]
        for kind in ("records","activities","coverage")}}


def observed_fingerprint(root):
    """Keep a broken pool observable for non-Wise review without decoding it."""
    from core import read_context
    from core.contracts.storage_values import ReadChangedError

    root = Path(root).resolve()
    path = root / RELATIVE_PATH
    if path.resolve() != path:
        return 'unreadable'
    if read_context.path_kind(path) != 'file':
        return None
    try:
        result = hashlib.sha256(read_context.file_bytes(path)).hexdigest()
    except ReadChangedError:
        raise
    except OSError:
        result = 'unreadable'
    return result


def write_candidate(root,doc):
    """Replace only the staged original-currency evidence document."""
    path=Path(root)/RELATIVE_PATH
    if doc==load(root) or not doc["records"] and not doc["activities"] and not doc["coverage"] and not path.exists():
        return False
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+".part")
    temp.write_text(yaml.safe_dump(doc,allow_unicode=True,sort_keys=False),encoding="utf-8",newline="\n")
    temp.replace(path)
    return True
