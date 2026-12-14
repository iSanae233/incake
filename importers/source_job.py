"""Isolated importer child for the monthly worker's explicit pipe protocol."""
from contextlib import redirect_stdout
from dataclasses import asdict
from functools import partial
import json
import os
from pathlib import Path
import sys
import traceback

from core.contracts.source_job import PORTABLE_DEMO_ROOT_ENV, VERSION, SourceReports


def _portable_sections(root, groups, _existing):
    """Name sections after all hooks have used the original statement paths."""
    result = []
    for filename, entries, account, importer in groups:
        original = Path(filename)
        if not original.is_relative_to(root) or not original.resolve().is_relative_to(root):
            raise ValueError("Portable demo source lies outside the selected workspace")
        result.append((original.relative_to(root).as_posix(), entries, account, importer))
    return result


def _full(root, command, request, reports, *, portable_sources):
    from importers.assembly import make_import_run
    from core.contracts.source_formats import wise_statement_period

    collecting = reports if command == "extract" else None
    source = Path(request["source"])
    originals = source.iterdir() if source.is_dir() else (source,)
    statements = [path for path in originals if path.is_file() and wise_statement_period(path.name)]
    run = make_import_run(root, request["month"], reports=collecting, wise_statement_paths=statements)
    args = [command, str(source.resolve()) if statements else request["source"]]
    if collecting is not None:
        args.extend(("-o", request["output"]))
    try:
        ingest = run.ingest(report_paths={}, reports=collecting)
        if collecting is not None and portable_sources:
            ingest.hooks.append(partial(_portable_sections, root))
        # Standalone Click retains its normal error display and exit codes.
        ingest.cli.main(args=args)
    except SystemExit as exc:
        if exc.code is not None and not isinstance(exc.code, int):
            print(exc.code, file=sys.stderr)
            return 1, {}
        return exc.code or 0, {}
    except Exception:
        traceback.print_exc()
        return 1, {}
    finally:
        reports.window = list(run.window.stats.values())
    return 0, {}


def _part_run(root, month, *, report_paths, reports, selected_channel, wise_statement_paths=()):
    from importers.assembly import make_import_run

    return make_import_run(root, month, report_paths=report_paths, reports=reports,
                           selected_channel=selected_channel, wise_statement_paths=wise_statement_paths)


def _combine_config(root, month):
    from config.config import load_config

    return load_config(root, month, pdf_passwords=())


def _scoped(command, spec, root, report_paths, *, reports=None):
    from core.application.source_history import alipayhk_dependencies
    from core.composition.source_reads import files as source_reads
    from importers.scoped import execute_request

    return execute_request(command, spec, root, report_paths,
                           make_import_run=_part_run, load_config=_combine_config,
                           history_dependencies=partial(alipayhk_dependencies, source_reads=source_reads), reports=reports)


def scoped_main(command, path, root, report_paths):
    """Compatibility protocol for the legacy source-part/source-combine CLI."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    code, result = _scoped(command, spec, root, report_paths)
    Path(spec["response"]).write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    return code


def main():
    request = json.load(sys.stdin.buffer)
    if request.get("schema") != VERSION:
        raise ValueError("unsupported source job protocol")
    root = Path(request["root"]).resolve()
    command = request["command"]
    portable_root = os.environ.pop(PORTABLE_DEMO_ROOT_ENV, None)
    portable_sources = bool(portable_root and Path(portable_root).resolve() == root)
    spec = request["request"]
    reports = SourceReports()



    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as output:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        with redirect_stdout(sys.stderr):
            if command in ("source-part", "source-combine"):
                code, result = _scoped(command, spec, root, {}, reports=reports)
            elif command in ("identify", "extract"):
                code, result = _full(root, command, spec, reports, portable_sources=portable_sources)
            else:
                raise ValueError("unknown source job")
        output.write(json.dumps(dict(schema=VERSION, result=result, reports=asdict(reports)),
                                ensure_ascii=False, default=str).encode("utf-8"))
    return code
