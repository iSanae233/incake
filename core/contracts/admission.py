"""Process-local write capabilities and narrow freshness port. No ticket/data I/O."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident
from weakref import WeakKeyDictionary
import os
from core.contracts.errors import CorrectionError

_current=ContextVar('ledger_write_permit',default=None)
_records=WeakKeyDictionary()


def _invalid(detail='此操作没有当前物理账本的有效写入许可。',code='invalid_execution_ticket'):
    return CorrectionError(detail,code=code,status=409)


class WritePermit:
    __slots__=('__weakref__',)
    def __new__(cls,*args,**kwargs):raise TypeError('WritePermit is issued only by verified admission scopes')
    def __reduce__(self):raise TypeError('WritePermit cannot be serialized')
    def __copy__(self):raise TypeError('WritePermit cannot be copied')
    def __deepcopy__(self,memo):raise TypeError('WritePermit cannot be copied')


def _record(permit):
    if not isinstance(permit,WritePermit):raise _invalid()
    item=_records.get(permit)
    if (not item or not item['active'] or item['pid']!=os.getpid() or item['thread']!=get_ident()):
        raise _invalid('写入许可已经退出或不属于当前执行者。',code='execution_ticket_lost')
    return item


def _verify(item,operation):
    if operation not in item['operations']:raise _invalid('写入许可不适用于本次操作。')
    # A caller-supplied success/verified boolean is never a proof result.
    result=item['fresh'](operation)
    if result is not None:raise _invalid('票据校验没有提供有效的受控结果。')


@contextmanager
def _issued_scope(physical_root,purpose,operations,fresh_verify,*,target_identity_of):
    ""
    if not isinstance(physical_root,str) or not physical_root or not isinstance(purpose,str) or not purpose or not callable(fresh_verify) or not callable(target_identity_of):raise _invalid()
    operations=frozenset(operations)
    if not operations or any(not isinstance(v,str) or not v for v in operations):raise _invalid()
    item={'root':physical_root,'purpose':purpose,'operations':operations,'fresh':fresh_verify,'target_identity_of':target_identity_of,'active':True,'pid':os.getpid(),'thread':get_ident()}
    for operation in operations:_verify(item,operation)
    permit=object.__new__(WritePermit);_records[permit]=item;token=_current.set(permit)
    try:yield permit
    finally:
        item['active']=False
        _current.reset(token)


@contextmanager
def applying(permit):
    item=_record(permit)
    for operation in item['operations']:_verify(item,operation)
    token=_current.set(permit)
    try:yield permit
    finally:_current.reset(token)


def allowed_target(requested_root,operation='issued-write',*,strict=False):
    permit=_current.get()
    if permit is None:return False
    item=_record(permit)
    # This fact reader comes only from the original checked issuer. Guard
    # callers cannot substitute a query alias or their own target normalizer.
    physical_root=item['target_identity_of'](requested_root)
    if type(physical_root) is not str or not physical_root:raise _invalid('目标根身份读取没有返回有效的物理身份。')
    if item['root']!=physical_root:
        if strict:raise _invalid('候选许可不能授权原账本或另一本物理账本。')
        return False
    _verify(item,operation)
    return True


def current_target_permit(requested_root,operation='issued-write'):
    if not allowed_target(requested_root,operation,strict=True):raise _invalid()
    return _current.get()
