"""Bind the inputs and measurement writer used by disposable restatement replays."""
from types import SimpleNamespace

from core.adapters.archive_ledger import inputs_for_months, load_entries
from core.adapters.policy_documents import discard_tree
from core.composition.measurement import replay


restatement = SimpleNamespace(inputs_for_months=inputs_for_months, load_entries=load_entries,
                              discard_tree=discard_tree, replay=replay)
