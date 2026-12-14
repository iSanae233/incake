"""Read the limited business facts needed to review a saved correction."""

def source_review_facts(root, correction_id, *, read_draft):
    draft = read_draft(root, correction_id)
    return {name: draft[name] for name in ("id", "revision", "created_at", "operations")}
