"""Bind a semantic chart to an observed workspace and policy revision."""
from core import chart_semantic
from core.contracts.read_revision import revision as read_revision


def policy_revision(hashes):
    return chart_semantic.digest(hashes)


def observe(root, inputs, *, queries):
    return chart_semantic.ChartContext(queries.scopes.root_key(root), policy_revision(queries.report_files.chart_policy_hashes(root)), read_revision(inputs))
