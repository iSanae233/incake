"""Read persisted manual/source associations and their root-bound proofs."""
from pathlib import Path
import yaml

from core import read_context
from core.adapters.json_files import atomic_bytes
from core.adapters.root_lock import locked_workspace
from core.adapters.saved_voucher_ref import internal_reference
from core.contracts.errors import CorrectionError

from core.contracts.operation_paths import MANUAL_SOURCE_LINKS as PATH, MANUAL_SOURCE_LINK_VERSION as VERSION
from core.domain.manual_source_facts import active_links as _active


def _load(root):
    p=Path(root)/PATH
    value=read_context.yaml_document(p) if p.exists() else {}
    if not isinstance(value,dict) or not isinstance(value.get('links',[]),list):
        raise CorrectionError('手工与账单关联记录无法读取，请保留现有记录后核查。',code='source_link_corrupt',status=409)
    for link in value.get('links',[]):
        if link.get('manual_proof'):link['manual_proof']=internal_reference(root,link['manual_proof'])
    return value or dict(version=VERSION,links=[])


def replace_links(root, document):
    with locked_workspace(root) as physical:
        path = physical/PATH
        if path.resolve()!=path:
            raise CorrectionError('手工与账单关联记录不属于当前账本。',code='source_link_corrupt',status=409)
        atomic_bytes(path,yaml.safe_dump(document,allow_unicode=True,sort_keys=False).encode('utf-8'))
