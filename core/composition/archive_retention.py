"""Wire the archive retention use cases to their physical edition controls."""
from functools import partial

from core import archive_retention
from core.adapters import archive_retirement


revision = partial(archive_retention.revision, files=archive_retirement)
payload = partial(archive_retention.payload, files=archive_retirement)
pin = partial(archive_retention.pin, files=archive_retirement)
prepare_correction_retention = partial(archive_retention.prepare_correction_retention, files=archive_retirement)
clean = partial(archive_retention.clean, files=archive_retirement)
retry = partial(archive_retention.retry, files=archive_retirement)
