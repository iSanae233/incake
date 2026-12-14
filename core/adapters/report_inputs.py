"""Fresh on-disk inputs shared by month digests and report materialization."""
from hashlib import sha256
from pathlib import Path
from core.adapters.durable_records import estimates_digest, load, read_register_items
from core.adapters.month_inventory import first_reporting_month
from core.adapters.policy_documents import FilePolicyInputs, read_optional_policy
from core.adapters.material_prior_error_records import read as read_material_prior_errors
from core.domain import accounting_policy
from core.domain.reporting_basis import validated
from core.read_context import file_bytes, fresh_optional_yaml


def reporting_facts(root):
    return validated(fresh_optional_yaml(Path(root) / 'config/reporting.yaml'))


def statement_policy(root):
    ""
    return read_optional_policy(root)


_CHART_POLICY_FILES = ('config/policy.yaml', 'config/policy-changes.yaml', 'config/accounting-engine.yaml')


def chart_policy_hashes(root):
    """Observe every policy input appearing in the chart revision."""
    root = Path(root)
    observed = {}
    for relative in _CHART_POLICY_FILES:
        try:
            observed[relative] = sha256(file_bytes(root/relative)).hexdigest()
        except FileNotFoundError:
            observed[relative] = None
    return observed


def effective_policy_digest(root, month):
    document, changes = _policy_files.pair(root)
    return accounting_policy.digest_document(accounting_policy.effective(month, document, changes))


def issue_digests(root, month):
    """当时生效的政策摘要与逐件折旧口径摘要（与 .policy.digest 同源）。

    inputs/ 里已经有 yaml 原件，摘要是**给人看的**：两版归档的 manifest
    一眼能看出「这次变的是政策还是事实」。
    """
    root = Path(root)
    try:
        pol_d = effective_policy_digest(root, month)
    except OSError:
        pol_d = ""
    try:
        est_d = estimates_digest(root, month)
    except OSError:
        est_d = ""
    return pol_d, est_d


def asset_schedule(root, item):
    if any(item.get(field) is None for field in ("life_months", "residual_rate", "method")):
        document, changes = _policy_files.pair(root)
    else:
        document, changes = _policy_files.projection(root), None
    return accounting_policy.depreciation_schedule(item, document, changes)


_policy_files = FilePolicyInputs()


class FileNotesInputs:
    first_reporting_month = staticmethod(first_reporting_month)
    """Read note evidence from the live or frozen root selected by the caller."""
    policy_files = _policy_files
    register_assets = staticmethod(read_register_items)
    ledger_assets = staticmethod(load)
    asset_schedule = staticmethod(asset_schedule)
    material_prior_errors = staticmethod(read_material_prior_errors)


def save_reporting_facts(root, facts):
    """Called inside the publication write scope after period and input validation."""
    import yaml
    from core.adapters.json_files import atomic_bytes

    atomic_bytes(Path(root) / "config/reporting.yaml",
                 yaml.safe_dump(facts, allow_unicode=True, sort_keys=False).encode("utf-8"))
