"""Detailed transaction snapshot shared by live views and immutable proofs."""
from decimal import Decimal
import json

from core import entry_records as entries, review_inputs
from core.contracts import archive_paths


def snapshot(root, ref, txn, *, source_root=None,account_names=None,override=None,include_entry_view=True,queries):
    source_root=source_root if source_root is not None else archive_paths.inputs_root(root,ref['month'],ref['archive']) if ref['archive'] else root
    names=account_names if account_names is not None else review_inputs.account_names(source_root)
    ov=override if override is not None else entries.read_override(source_root,ref['month'],ref['entry_id'], entry_files=queries.entry_files) if ref['source']=='bill' and ref['stage']=='posted' else {}
    content=entries.content_of(txn,ov) if ref['stage']=='posted' else dict(source_revision=ref['content_revision'])
    ev=None;edit=None;adjustment=None
    if ref['source'] in ('manual','bill') and ref['entry_id'] and ref['stage']=='posted':
        fields=entries.manual_fields_for(txn) if ref['source']=='manual' else entries.bill_fields_for(txn)
        if include_entry_view:ev=entries.view(source_root,ref['entry_id'],ref['month'],txn,ref['source'],ov,editable_fields=fields, queries=queries)
        edit=dict(date=str(txn.date),payee=txn.payee or '',note=entries.effective_note(txn,ov))
        if ref['source']=='manual':
            try:
                parts=entries.decompose(txn)
                from core.domain import manual_double
                if parts['kind'] == manual_double.KIND:
                    edit.update(manual_double.edit_values(txn, manual_double.record_of(txn)))
                else:
                    edit.update(kind=parts['kind'],account_id=parts['account'],sub_account=parts['account'],amount=format(parts['amount'],'f'),
                                currency=parts['currency'],note=parts['note'])
                    if parts['to_account']:edit.update(to_account_id=parts['to_account'],to_sub_account=parts['to_account'])
                    if parts['category']:edit['category']=parts['category']
                if parts.get('prepaid'):
                    from core.domain import prepayments
                    record = prepayments.registration(txn)
                    edit.update(prepaid=parts['prepaid'], prepaid_preview=prepayments.preview(
                        {'cost':Decimal(record['cost']),'currency':record['currency']}, parts['prepaid']))
            except entries.EntryError:edit=None
        else:
            category=entries.category_facets(txn,names)['category']
            if category:edit['category']=ov.get('account') or category
            if ov.get('transfer_account'):edit['transfer_account_id']=ov['transfer_account']
            if ov.get('add_rule'):edit['add_rule']=ov['add_rule']
    if ref['source']=='adjustment':
        adjustment=dict(date=str(txn.date),narration=txn.narration or '',lines=[
            dict(account=p.account,debit=format(p.units.number,'f') if p.units.number>=0 else None,
                 credit=format(p.units.number.copy_abs(),'f') if p.units.number<0 else None,
                 currency=p.units.currency) for p in txn.postings if p.units])
        if (txn.meta or {}).get('related_original'):
            from core.application.voucher_locator import internal_reference
            adjustment['related_original']=internal_reference(root,json.loads(txn.meta['related_original']), scopes=queries.scopes)
    result=dict(transaction=dict(id=ref['entry_id'],date=str(txn.date),payee=txn.payee or '',
                narration=txn.narration or '',note=entries.effective_note(txn,ov),source=ref['source'],
                version=entries.version_of(content)),
                postings=[dict(line=i+1,account=p.account,account_name=names.get(p.account,p.account),
                               units=format(p.units.number,'f') if isinstance(getattr(p.units,'number',None),Decimal) else '',unit=getattr(p.units,'currency',''),
                               debit=format(p.units.number,'f') if isinstance(getattr(p.units,'number',None),Decimal) and p.units.number>=0 else None,
                               credit=format(p.units.number.copy_abs(),'f') if isinstance(getattr(p.units,'number',None),Decimal) and p.units.number<0 else None,
                               **({'cost':str(p.cost)} if p.cost else {}),
                               **({'price':str(p.price)} if p.price else {})) for i,p in enumerate(txn.postings)],
                entry_view=ev,edit_values=edit,adjustment_value=adjustment)
    if ref['entry_id'] and not ref.get('archive') and ref['stage']=='posted':
        from core import voucher_annotations
        annotation=voucher_annotations.current(source_root,ref,txn,ov, queries=queries)
        if annotation['revision']!='0':
            note=annotation['value'];result['transaction']['note']=note
            if result['entry_view'] is not None:result['entry_view']={**result['entry_view'],'note':note}
            if result['edit_values'] is not None:result['edit_values']={**result['edit_values'],'note':note}
    return result


def snapshot_changes(before,after):
    changes=[]
    for key,label in (('date','日期'),('payee','对方'),('narration','摘要'),('note','备注')):
        if before['transaction'][key]!=after['transaction'][key]:
            changes.append(dict(field=key,label=label,before=before['transaction'][key],after=after['transaction'][key]))
    if before['postings']!=after['postings']:
        changes.append(dict(field='postings',label='记账内容',before=before['postings'],after=after['postings']))
    return changes
