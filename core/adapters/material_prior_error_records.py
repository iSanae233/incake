"""Frozen disclosure evidence for a user-confirmed material prior-period error."""
import json
from pathlib import Path

from core.adapters.json_files import atomic_json
from core.contracts.errors import CorrectionError
from core.read_context import file_bytes


PATH = 'evidence/material-prior-errors.json'


def read(root):
    path = Path(root) / PATH
    try:
        document = json.loads(file_bytes(path))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:
        raise CorrectionError('前期差错披露依据无法读取，请保留记录后核对。',
                              code='material_prior_error_evidence_invalid', status=409) from error
    if (not isinstance(document, dict) or document.get('version') != 1
            or not isinstance(document.get('records'), list)
            or any(not isinstance(row, dict) or not isinstance(row.get('id'), str)
                   or not isinstance(row.get('months'), list) or not isinstance(row.get('opening'), dict)
                   for row in document['records'])):
        raise CorrectionError('前期差错披露依据格式有误，请保留记录后核对。',
                              code='material_prior_error_evidence_invalid', status=409)
    return document['records']


def append_candidate(root, record):
    path = Path(root) / PATH
    records = read(root)
    if path.resolve() != path or any(row['id'] == record['id'] for row in records):
        raise CorrectionError('前期差错披露依据的位置或编号无法核实。',
                              code='material_prior_error_evidence_invalid', status=409)
    atomic_json(path, {'version': 1, 'records': [*records, record]})
    return file_bytes(path)
