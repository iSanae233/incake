"""Store the interim approval watermark and observe its exact extract input."""
from hashlib import sha256
from pathlib import Path

from core.adapters.json_files import atomic_json, read_json
from core.contracts.admission import current_target_permit
from core.contracts.errors import CorrectionError
from core.contracts.period import correction_month

DIRECTORY = "evidence/interim-state"


def path(root,month):
    return Path(root)/DIRECTORY/(correction_month(month)+'.json')



def read(root,month):
    try:value=read_json(path(root,month))
    except (ValueError,OSError):raise CorrectionError('有效账批准水位无法读取，请保留现有记录后核查。',code='interim_state_invalid',status=409) from None
    if value is not None and (value.get('version')!=1 or value.get('month')!=month):
        raise CorrectionError('有效账批准水位不属于该期间。',code='interim_state_invalid',status=409)
    return value



def candidate_write(root, month, value):
    """Prepare the watermark only on the root admitted for existing writes."""
    current_target_permit(root)
    atomic_json(path(root,month),value)


def clear(root,month):
    path(root,month).unlink(missing_ok=True)


def clear_candidate(root,month):
    current_target_permit(root)
    clear(root,month)


def extract_revision(root,month):
    record = Path(root)/'ledger'/f'extracted-{correction_month(month)}.bean'
    return sha256(record.read_bytes()).hexdigest() if record.is_file() else None
