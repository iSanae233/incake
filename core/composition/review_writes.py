"""Bind review edits to the existing scoped queue file writer."""
from core.adapters.review_edit_file import FileReviewEdits
from core.adapters.policy_documents import FilePolicyInputs
from core.composition.publication import guard

review_files = FileReviewEdits(write_scope=guard.write_scope, policy_files=FilePolicyInputs())
