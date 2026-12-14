"""Bind the correction publication workflow to the controlled WAL and worker files."""
from functools import partial

from core import correction_publication, interim_state
from core.adapters import correction_artifacts, correction_publication_store, interim_records
from core.composition.archive_retention import clean
from core.composition.publication import guard
from core.correction_retention import finish_retention as _retention


publish = partial(correction_publication.publish, storage=correction_publication_store,
                  receipts=correction_artifacts, clean_archives=clean, publication_scope=guard.owner)
restore = partial(correction_publication.restore, storage=correction_publication_store, receipts=correction_artifacts, publication_scope=guard.owner)


finish_retention = partial(_retention, receipts=correction_artifacts, clean_archives=clean)

prepare_interim = partial(interim_state.prepare, store=interim_records)
