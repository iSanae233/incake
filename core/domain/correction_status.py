"""Public correction state and allowed actions from an already observed draft."""
def allowed_actions(draft):
    state=draft['state']
    if draft.get('_task_pending') and state not in ('previewing','recovery_required'):return []
    if state in ('draft','failed'):return ['edit','preview','cancel']
    if state=='ready':return ['edit','preview',*(['execute'] if (draft.get('_preview') or {}).get('can_execute') else []),'cancel']
    if state=='previewing':return ['cancel']
    if state=='recovery_required':return ['recover']
    if (state=='completed' and (draft.get('_execution') or {}).get('phase')=='completed'
            and ((draft.get('_execution') or {}).get('result') or {}).get('retention_pending')):
        return ['retry_retention']
    return []



def public(draft):
    operations=[]
    for op in draft['operations']:
        clean={k:v for k,v in op.items() if not k.startswith('_')}
        if op.get('_display_changes') is not None:clean['display_changes']=op['_display_changes']
        if op.get('_summary'):clean['summary']=op['_summary']
        operations.append(clean)
    return {**{k:v for k,v in draft.items() if not k.startswith('_')},'operations':operations,
            'allowed_actions':allowed_actions(draft)}



def summary(draft):
    row=public(draft)
    return {k:row[k] for k in ('id','revision','state','created_at','updated_at','months','summary','reason','allowed_actions')}
