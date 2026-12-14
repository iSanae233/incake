"""Bind the entry edit to its root-locked manual voucher move publisher."""
from functools import partial
from copy import deepcopy
import os
from pathlib import Path

from core.application import entry_commands as entries
from core.composition.publication import guard
from core.adapters import manual_voucher_publication
from core.adapters.manual_entry_files import write_chunks
from core.composition.review_writes import review_files
from core.application.manual_prepayment import local_quote
from core.entry_records import MissingPrepaidQuote
from core.ledger_months import impacted_closed


def prepare_counter(root, target):
    from core.adapters.account_declaration_file import ManualCounterWriter
    from core.adapters.root_lock import locked_workspace
    from core.application.account_booking import normalize_counter_accounts

    with locked_workspace(root) as physical:
        normalize_counter_accounts(physical, {target}, writer=ManualCounterWriter(physical))


_update_entry = partial(entries.update, prepare_counter=prepare_counter, manual_moves=manual_voucher_publication,
                        review_files=review_files,protection=guard,write_chunks=write_chunks)

_create_entry = partial(entries.create, prepare_counter=prepare_counter, protection=guard,
                        write_chunks=write_chunks, manual_moves=manual_voucher_publication)
delete_entry = partial(entries.delete,protection=guard,write_chunks=write_chunks)


def _with_official_quote(root, action, *, months, queries):
    """If needed, acquire a real observation between two checked write attempts."""
    from core.adapters.market_quotes import fetch_fiat_acquisition
    from core.adapters.root_binding import FileRootBinding
    from core.adapters.root_lock import is_held
    from core.application.durable_pricing import _historic_observations
    from core.application.write_admission import controlled
    from core import runs
    from core.contracts.errors import CorrectionError

    binding = FileRootBinding()
    location = binding.fresh_root(root)
    local = partial(local_quote, queries=queries)
    try:
        return action(local)
    except MissingPrepaidQuote as exc:
        if (is_held(location.identity) or os.environ.get('LEDGER_CORRECTION_OFFLINE') == '1'
                or controlled(root) or impacted_closed(root, months(), has_issued=queries.month_reads.has_issued,
                                                       list_months=queries.month_reads.known_months)):
            raise
        request = exc.request
        observation = _historic_observations((request,), fetch_fiat_acquisition).get(request)
        if observation is None:
            raise
        on, rate, _provider = observation
        if binding.fresh_root(root) != location:
            raise CorrectionError('账本位置已变化，请重新保存。', code='ledger_signature_changed', status=409)

        def verified(selected, current):
            if binding.fresh_root(selected) != location:
                raise CorrectionError('账本位置已变化，请重新保存。', code='ledger_signature_changed', status=409)
            active = runs.active(root)
            if active and active.get('stage') in ('apply','book','all','close'):
                raise CorrectionError('入账或结账任务正在进行，请等它跑完再保存。', code='ledger_busy',status=409)
            return local(selected, current) or ((on, rate) if current == request else None)

        return action(verified)


def create_entry(root, payload, now=None, *, queries):
    if not isinstance(payload, dict) or payload.get('prepaid') is None:
        return _create_entry(root, payload, now, queries=queries)
    value = deepcopy(payload)
    return _with_official_quote(root, lambda lookup: _create_entry(root, value, now, queries=queries, quote_lookup=lookup),
                                months=lambda:[str(value.get('date') or '')[:7]], queries=queries)


def update_entry(root, entry_id, patch, version=None, now=None, *, queries, settlement_evidence=None):
    from core.contracts.identity import MANUAL_VOUCHER_ID

    if not MANUAL_VOUCHER_ID.fullmatch(str(entry_id)):
        return _update_entry(root, entry_id, patch, version, now, queries=queries)
    value = deepcopy(patch)

    def months():
        hit = queries.entry_files.manual_index(root).get(entry_id, {})
        return [hit.get('month'), str((value or {}).get('date') or '')[:7]]

    return _with_official_quote(root, lambda lookup: _update_entry(root, entry_id, value, version, now,
                                queries=queries, quote_lookup=lookup, settlement_evidence=settlement_evidence),
                                months=months, queries=queries)
