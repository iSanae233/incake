"""Observe and publish approved reference anchors for migrated original expenses."""
from pathlib import Path

from core.adapters import json_files
from core.contracts.admission import current_target_permit
from core.domain.refund_reference import reference_for


PATH = 'evidence/correction-reference-anchors.json'


def read_anchors(root):
    return json_files.read_json(Path(root)/PATH,{})


def save_candidate_anchors(root, anchors):
    current_target_permit(root)
    json_files.atomic_json(Path(root)/PATH,anchors)


def anchored_reference(source,month,identity,txn,category,original_amount,original_currency):
    anchor=read_anchors(source).get(month+'|'+identity)
    if not anchor:
        return None
    return reference_for(anchor,month,identity,txn,category,original_amount,original_currency)
