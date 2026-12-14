"""Read the durable accounting engine revision without loading measurement."""
from pathlib import Path
import json
from core.read_context import fresh_optional_yaml


PATH = 'config/accounting-engine.yaml'


def of_root(root):
    path = Path(root)/PATH
    doc = fresh_optional_yaml(path, missing={'version': 1}) or {}
    version = doc.get('version')
    if type(version) is not int or version not in (1,2): raise ValueError('未知会计计算版本，不能猜测历史口径')
    return version


def install(root):
    path = Path(root)/PATH
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps({'version':2,'pnl_translation':'fixed_by_recognition_month'},
                               ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
