"""Bind the publication gate to its physical workspace and journal records."""
from core.adapters import publication_records
from core.application.publication_guard import PublicationGuard


guard = PublicationGuard(publication_records)
