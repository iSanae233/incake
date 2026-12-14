""
from core.contracts import admission


def can_write(root,operation='issued-write'):
    return admission.allowed_target(root,operation)


def controlled(root,operation='issued-write'):
    return admission.allowed_target(root,operation,strict=True)


applying=admission.applying


def current_permit(root,operation='issued-write'):
    return admission.current_target_permit(root,operation)
