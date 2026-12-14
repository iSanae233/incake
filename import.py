#!/usr/bin/env python
"""Document import, diagnosis and scoped source subprocess entry."""

from functools import partial
import os
from pathlib import Path
import sys

from core.contracts import importer_versions as version_metadata


def importer_versions():
    """Return release versions without loading workspaces or constructing providers."""
    return version_metadata.snapshot()


def main():
    args = sys.argv[1:]
    if args == ["source-job"]:
        from importers import source_job
        return source_job.main()

    from importers.assembly import make_import_run

    root = Path(os.environ.get("LEDGER_ROOT") or Path(__file__).resolve().parent)
    month = os.environ.get("LEDGER_MONTH") or None
    reports = {key: value for key, value in os.environ.items() if key.startswith("LEDGER_") and key.endswith("_REPORT")}
    if len(args) == 2 and args[0] in ("source-part", "source-combine"):
        from importers.source_job import scoped_main
        return scoped_main(args[0], args[1], root, reports)
    purpose = "diagnosis" if args and args[0] == "diagnose" else "recognition"
    run = make_import_run(root, month, report_paths=reports, purpose=purpose)
    if args and args[0] == "diagnose":
        from core.application.source_history import alipayhk_dependencies
        from core.composition.source_reads import files as source_reads
        from importers import diagnose
        return diagnose.main(args[1:], run.registry, run.config, history_dependencies=partial(alipayhk_dependencies, source_reads=source_reads),
                             root=run.root, month=run.month, window=run.window)
    return run.ingest(report_paths=reports)()


if __name__ == "__main__":
    sys.exit(main())
