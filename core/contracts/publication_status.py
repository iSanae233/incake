"""A verified read-only status observation for one physical workspace."""
from contextlib import contextmanager
from contextvars import ContextVar


_observation = ContextVar('ordinary_apply_status',default=None)


@contextmanager
def observe_apply_status(physical):
    state = {'active':True,'physical':physical}
    token = _observation.set(state)
    try:
        yield
    finally:
        state['active'] = False
        _observation.reset(token)


def observes_status(physical):
    value = _observation.get()
    return bool(value and value['active'] and value['physical']==physical)
