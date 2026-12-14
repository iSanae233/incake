"""Ordinary draft persistence with one exact workspace lock and record owner."""
from core.adapters import correction_draft_file, correction_records, correction_task_records
from core.adapters.legacy_read_identity import root_key


lock = correction_task_records.lock
load = correction_records.load
owned_drafts = correction_records._all
timestamp = correction_task_records.timestamp
reopen = correction_task_records.save
discard_preview = correction_task_records.discard_preview
append_event = correction_task_records.append_event


def create(root,cid,**approved):
    root = correction_task_records._verify_locked(root)
    return correction_draft_file.create_draft(root,cid,root_key=root_key(root),**approved)


def update(root,cid,**approved):
    root = correction_task_records._verify_locked(root)
    return correction_draft_file.update_draft(root,cid,**approved)
