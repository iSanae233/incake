"""Persisted correction overlays for source records, scoped to their ledger."""
from pathlib import Path
import yaml
from core.adapters.saved_voucher_ref import internal_reference
from core.contracts.source_evidence import overlay_error as error

from core.contracts.operation_paths import SOURCE_CORRECTIONS as PATH


def load(root):
    from core import read_context
    p=Path(root)/PATH
    if read_context.path_kind(p) != 'file':return dict(version=1,records=[])
    try:doc=read_context.yaml_document(p)
    except (ValueError,yaml.YAMLError):raise error('来源更正依据无法读取，请保留记录后核查。') from None
    if not isinstance(doc,dict) or doc.get('version')!=1 or not isinstance(doc.get('records'),list):
        raise error('来源更正依据格式不完整，请先核查。')
    for record in doc['records']:
        if record.get('source'):record['source']=internal_reference(root,record['source'])
    return doc


def active(root,source_month=None):
    return [r for r in load(root)['records'] if not r.get('superseded_by') and not r.get('withdrawn')
            and (source_month is None or r['source_month']==source_month)]
