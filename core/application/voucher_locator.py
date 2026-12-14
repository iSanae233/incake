"""Encode and rebind legacy locators; no voucher lifecycle or write authority."""
from core.contracts.voucher_locator import decode_locator, encode_locator, rebind_proof
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest as digest, transaction_content as _txn_content
from core.contracts.period import correction_month as _month
from core.contracts.query_scope import IssuedVoucherScope
from core.domain.voucher_transaction import AUTO_TXN_RANK


def voucher_ref(root, month, txn, entry_id=None, source='other', archive=None,
                stage='posted', ordinal=0, *, issued_scope: IssuedVoucherScope | None = None, scopes):
    month = _month(month)
    if issued_scope is not None and issued_scope.month == month:
        if stage != 'posted' or archive not in (None, issued_scope.archive):
            raise CorrectionError('凭证不属于指定发行口径。', 'archive')
        locator_root, archive = issued_scope.root_key, issued_scope.archive
    else:
        locator_root, archive = scopes.voucher_selection(root, month, archive)
    return selected_voucher_ref(locator_root, month, txn, entry_id, source, archive, stage, ordinal,
                                digest(_txn_content(txn)))


def selected_voucher_ref(locator_root, month, txn, entry_id, source, archive, stage, ordinal, signature):
    ""
    if stage not in ('posted','extracted'):
        raise CorrectionError('无法识别这笔记录的状态', 'stage')
    if (txn.meta or {}).get('adjustment_id'):
        entry_id,source = txn.meta['adjustment_id'],'adjustment'
    if entry_id is not None:ordinal=0
    if source == 'other' and AUTO_TXN_RANK.keys() & (txn.tags or ()):
        source = 'automatic'
    payload = dict(v=1, root=locator_root, month=month, entry_id=entry_id, source=source,
                   archive=archive, stage=stage, signature=signature, ordinal=ordinal)
    owner=(txn.meta or {}).get('source_month')
    if owner:payload['source_month']=owner
    locator = encode_locator(payload)
    return dict(month=month, entry_id=entry_id, source=source, archive=archive, stage=stage,
                content_revision=signature, locator=locator,**({'source_month':owner} if owner else {}))


def bind_saved(root, ref, owner, *, scopes):
    return rebind_proof(ref, scopes.root_key(root), owner)


def internal_reference(root, ref, *, scopes):
    """Rebase a trusted proof supplied by the caller after copying a workspace."""
    owner = decode_locator(ref["locator"]).get("voucher_proof_owner")
    return bind_saved(root, ref, owner, scopes=scopes) if owner else ref
