"""Bind Wise extraction to the qualified saved funding and history readers."""
from functools import partial
from types import SimpleNamespace

from core import wise_funding, wise_original_currency
from core.composition.source_reads import files as source_reads
from core.composition.refund_queries import files as refund_files, saved_original_references


wise_reads = SimpleNamespace(
    aggregate_bytes=source_reads.aggregate_bytes,
    funding=SimpleNamespace(
        load=wise_funding.load, basis=wise_funding.basis,
        resolve=partial(wise_funding.resolve,source_reads=source_reads),
        already_booked=partial(wise_funding.already_booked,source_reads=source_reads),
        confirmed_category=partial(wise_funding.confirmed_category,mode_of=refund_files.policy_files.matching_mode,
                                   source_reads=source_reads),
        preserve_linked_original=partial(wise_funding.preserve_linked_original,saved_refunds=saved_original_references,
                                         mode_of=refund_files.policy_files.matching_mode,source_reads=source_reads),
        encoded_metadata=wise_funding.encoded_metadata,
    ),
    originals=SimpleNamespace(
        source_activity=wise_original_currency.source_activity,
        coverage=wise_original_currency.coverage,
        history_months=partial(wise_original_currency.history_months,refund_files=refund_files),
        REPORT_ENV=wise_original_currency.REPORT_ENV,
    ),
)
