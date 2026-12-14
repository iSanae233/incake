"""Account, transfer and currency options for authoring an ordinary voucher."""
from base64 import urlsafe_b64decode
from datetime import date
import json

from core.domain import policy_rules as policy
from core.domain.account_vocabulary import counter_account_option
from core import entry_records as entries
from core.account_declarations import list_accounts
from core.contracts.errors import CorrectionError
from core.entry_records import account_choices, valid_date
from core.voucher_resolution import refs_for_month, resolve_ref


def option_target(root,locator, *, queries):
    if not locator:return None
    current=None
    try:
        ref,txn=resolve_ref(root,locator, queries=queries)
        if ref['archive'] or ref['stage']!='posted' or ref['source']!='manual':
            if ref['entry_id']:
                current=next((r for m in queries.month_reads.known_months(root) for r,t in refs_for_month(root,m, queries=queries)
                              if r['entry_id']==ref['entry_id'] and r['source']==ref['source']),None)
            raise CorrectionError('请打开当前可编辑的手工原记录后再更正。','target_locator','voucher_stale',409,current_ref=current)
        return txn
    except CorrectionError as exc:
        if 'current_ref' in exc.extra:raise


        try:
            payload=json.loads(urlsafe_b64decode(locator+'='*(-len(locator)%4)))
            if payload.get('root')==queries.scopes.root_key(root) and payload.get('entry_id'):
                current=next((r for m in queries.month_reads.known_months(root) for r,t in refs_for_month(root,m, queries=queries)
                              if r['entry_id']==payload['entry_id'] and r['source']==payload.get('source')),None)
        except (ValueError,TypeError,UnicodeDecodeError):pass
        raise CorrectionError(exc.detail,'target_locator','voucher_stale',409,current_ref=current) from exc


def manual_options(root,when,*,kind=None,account_id=None,sub_account=None,currency=None,target=None,policy_files,include_counters=False):
    try:original=entries.decompose(target) if target is not None else {}
    except entries.EntryError as exc:raise CorrectionError(str(exc),'target_locator','source_readonly') from exc
    kind=kind or original.get('kind') or 'expense'
    if kind not in entries.KINDS:raise CorrectionError('请选择收入、支出或转账。','kind')
    selected=account_id if account_id is not None else original.get('account')
    if selected is not None and not isinstance(selected,str):raise CorrectionError('请选择有效的账户。','account_id')
    if sub_account is not None and not isinstance(sub_account,str):raise CorrectionError('请选择有效的账户余额。','sub_account')
    pol=policy_files.optional_projection(root) or {}
    selected_currency=currency or original.get('currency') or policy.get('functional_currency','CNY',pol)
    supported=policy.currencies(pol)
    if not isinstance(selected_currency,str) or not entries.CCY_RE.fullmatch(selected_currency):
        raise CorrectionError('币种应为大写字母或数字。','currency')
    from core.domain.manual_double import KIND
    from core.application.account_availability import funding_accounts

    if kind == KIND:
        from core.application.manual_double import account_options

        options = account_options(root, when, policy_files=policy_files, prior=target).values()
        fields = ("account", "name", "role", "currencies", "normal_side", "counter_label", "retained_side")
        return dict(kind=kind, currency=selected_currency, currencies=list(supported),
                    functional_currency=policy.get('functional_currency','CNY',pol),
                    kinds=[dict(value=k,label=v) for k,v in (('income','收入'),('expense','支出'),('transfer','转账'),(KIND,'复式记账'))],
                    source_accounts=[], target_accounts=[], categories=[], prepaid_accounts=[],
                    ledger_accounts=[{key: row[key] for key in fields if key in row} for row in options],
                    can_create_counter_account=include_counters,
                    required_fields=['kind','date','debit','credit','amount','currency'], validation_issues=[])
    issues=[]
    if selected_currency not in supported:issues.append(dict(field='currency',detail='请选择账本支持的币种。'))
    try:resolved=entries.resolve_account(root,selected,sub=sub_account,as_of=when) if selected else None
    except entries.EntryError as exc:
        issues.append(dict(field=exc.field or 'account_id',detail=str(exc)))
        # Keep the complete new-date choice domain, even when the old
        # selection has closed. Resolving choices must not trap the editor.
        resolved=selected if selected and not selected.startswith('acct-') else None
    previous = {original.get("account"), original.get("to_account")} if original.get("kind") == kind else set()
    choices=account_choices(root,when,pol=pol,retained_accounts=previous)
    eligible = {row["account"] for row in funding_accounts(root, as_of=when)}
    sources=[]
    for row in choices:
        account = row["account"]
        if account in eligible or account in previous:
            sources.append(row)
        elif account == resolved:
            sources.append({**row, "allowed": False, "reason": row["reason"] or "该科目不能作为日常付款工具。"})
    hit=next((r for r in sources if r['account']==resolved),None)
    currencies=(hit['currencies'] if hit else list(supported))
    if hit and not hit['allowed'] and not any(i['field']=='account_id' for i in issues):
        issues.append(dict(field='account_id',detail=hit['reason']))
    if selected_currency not in currencies:
        if not any(i['field']=='currency' for i in issues):
            issues.append(dict(field='currency',detail='所选账户不支持当前币种，请核对金额后重新选择。'))
    targets=[]
    if kind=='transfer':
        for row in sources:
            value=dict(row)
            if value['account']==resolved:value.update(allowed=False,reason='转入与转出不能是同一个账户余额')
            elif selected_currency not in value['currencies']:value.update(allowed=False,reason='该账户余额不支持所选币种')
            targets.append(value)
    declared={row['account']:row for row in list_accounts(root)}
    categories=[] if kind=='transfer' else [dict(account=row['account'],name=row['cn_l2'], cn_l1=row['cn_l1'],root=declared[row['account']]['root'])
        for row in entries.category_rows(root,'inc' if kind=='income' else 'exp',as_of=when)
        if not declared[row['account']]['currencies'] or selected_currency in declared[row['account']]['currencies']]
    can_create_counter_account = False
    if include_counters and kind != "transfer":
        counters, counter_allowed = entries.manual_counter_scope(root, when, resolved, policy_files=policy_files,
            retained_category=original.get("category") if original.get("kind") == kind else None)
        categories.extend(counter_account_option(row) for row in counters)
        can_create_counter_account = bool(counter_allowed and hit and hit["allowed"] and not issues)
    base = policy.get('functional_currency','CNY',pol)
    prepaid_accounts = []
    if kind == 'expense' and hit and hit['allowed'] and selected_currency in currencies:
        prepaid_accounts = [dict(account=row['account'], name=row['cn_l2'], cn_l1=row['cn_l1'], root='Expenses')
            for row in entries.category_rows(root, 'exp') if row['cn_l1'] != '折旧费用'
            and (not declared[row['account']]['currencies'] or base in declared[row['account']]['currencies'])]
    return dict(kind=kind,currency=selected_currency,kinds=[dict(value=k,label=v) for k,v in (('income','收入'),('expense','支出'),('transfer','转账'))],
                source_accounts=sources,target_accounts=targets,categories=categories,currencies=currencies,
                **({"can_create_counter_account": can_create_counter_account} if include_counters else {}),
                prepaid_accounts=prepaid_accounts,functional_currency=base,
                required_fields=['kind','date','account_id','amount','currency','to_account_id' if kind=='transfer' else 'category'],
                validation_issues=issues)
