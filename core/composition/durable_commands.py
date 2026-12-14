"""Select root-locked durable estimate storage."""
from functools import partial

from core.adapters.durable_records import FileEstimateEdits
from core.application import durable_estimates
from core.composition.publication import guard

estimate_files = FileEstimateEdits()

append_estimate = partial(durable_estimates.append_estimate,storage=estimate_files,require_write=partial(guard.require,write=True))
