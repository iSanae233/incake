""
from pathlib import Path
from core.adapters.durable_records import estimates_digest
from core.adapters.report_inputs import effective_policy_digest
from core.contracts.month_files import LEDGER_DIGEST, MAIN_DIGEST, POLICY_DIGEST, PRICES_DIGEST


def write_digests(root, month, *, queries):
    destination = Path(root) / "reports" / month
    destination.mkdir(parents=True, exist_ok=True)
    policy = effective_policy_digest(root, month)
    estimates = estimates_digest(root, month)
    markers = (
        (POLICY_DIGEST, f"v2:\n{policy}\n{estimates}"),
        (PRICES_DIGEST, queries.month_reads.prices_digest(root, month)),
        (MAIN_DIGEST, queries.month_reads.main_digest(root, month)),
        (LEDGER_DIGEST, queries.month_digest(root, month)),
    )
    paths = []
    for name, digest in markers:
        path = destination / name
        path.write_text(digest + "\n", encoding="utf-8")
        paths.append(path)
    return paths


def refresh_presentation_digest(origin, candidate, month, *, queries):
    """Advance a current marker without hiding pre-existing financial drift."""
    relative = Path("reports") / month / LEDGER_DIGEST
    prior = Path(origin) / relative
    if prior.is_file() and prior.read_text(encoding="utf-8").strip() == queries.month_digest(origin, month):
        (Path(candidate) / relative).write_text(queries.month_digest(candidate, month) + "\n", encoding="utf-8")
