""
from functools import partial

from core.adapters.refund_files import FileRefundFacts
from core.application import refund_evidence, refund_queries
from core.composition.source_reads import files as source_reads


files = FileRefundFacts(source_reads)
candidates_payload = partial(refund_queries.candidates_payload,files=files)
resolve_original = partial(refund_queries.resolve_original,files=files)
saved_original_references = partial(refund_evidence.saved_original_references,files=files)
