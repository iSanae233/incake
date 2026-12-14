"""Bind the existing process writer's fresh issuance observation."""
from datetime import date
from functools import partial

from core.adapters.monthly_records import has_issued
from core.contracts import admission, month_admission


_controlled = partial(admission.allowed_target, strict=True)


def require_ended(month, *, today=None):
    return month_admission.require_ended(month, today=today if today is not None else date.today())


def require_apply_period(root, month, *, today=None):
    return month_admission.require_apply_period(
        root, month, today=today if today is not None else date.today(), has_issued=has_issued, controlled=_controlled)


def require_unissued(root, month):
    return month_admission.require_unissued(root, month, has_issued=has_issued, controlled=_controlled)


def require_stage(root, month, stage, *, today=None):
    return month_admission.require_stage(
        root, month, stage, today=today if today is not None else date.today(), has_issued=has_issued, controlled=_controlled)
