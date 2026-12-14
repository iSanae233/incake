"""Pure in-memory request memo lifecycle; shared values, no file/root discovery."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from pathlib import Path

_current=ContextVar('ledger_read_context',default=None)
_dependencies=ContextVar('ledger_read_dependencies',default=None)
_captures=ContextVar('ledger_read_captures',default=())


def active():
    return _current.get() is not None


@contextmanager
def scope():
    if _current.get() is not None:
        yield
        return
    token=_current.set({});dependencies=_dependencies.set({})
    try:yield
    finally:
        _dependencies.reset(dependencies)
        _current.reset(token)


def memo(namespace,key,factory,*,copy=False):
    values=_current.get()
    if values is None:return factory()
    marker=(namespace,key)
    if marker not in values:
        with capture() as observed:value=factory()
        values[marker]=value
        if _dependencies.get() is not None:_dependencies.get()[marker]=tuple(observed)
    else:
        for observation in (_dependencies.get() or {}).get(marker,()):observe(observation)
    return deepcopy(values[marker]) if copy else values[marker]


@contextmanager
def fresh():
    """Suspend read reuse for execution-time guards, including nested callers.

    An earlier protected read is never an authority for a later write. Restore
    its read scope afterward without importing operational files into it.
    """
    token = _current.set(None)
    dependencies = _dependencies.set(None)
    try:
        yield
    finally:
        _dependencies.reset(dependencies)
        _current.reset(token)



def observe(observation):
    """Propagate immutable observations, never validate or grant authority."""
    for collected in _captures.get():
        if observation not in collected:collected.append(observation)


@contextmanager
def capture():
    ""
    collected=[];token=_captures.set((*_captures.get(),collected))
    try:yield collected
    finally:_captures.reset(token)


def cached(namespace,*,copy=False):
    """For explicitly pure read functions; all arguments are cache identity."""
    def decorate(fn):
        @wraps(fn)
        def read(*args,**kwargs):
            if _current.get() is None:return fn(*args,**kwargs)
            key=(tuple(str(v) if isinstance(v,Path) else v for v in args),tuple(sorted(kwargs.items())))
            return memo(namespace,key,lambda:fn(*args,**kwargs),copy=copy)
        return read
    return decorate
