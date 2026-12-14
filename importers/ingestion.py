"""Read-only document identification and journal extraction for one import run."""
from datetime import date
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from textwrap import indent

import click

from core.journal.core import data


FILE_TOO_LARGE_THRESHOLD = 8 * 1024 * 1024
DUPLICATE = "__duplicate__"


class Importer:
    @property
    def name(self):
        return f"{type(self).__module__}.{type(self).__name__}"

    def identify(self, filepath):
        raise NotImplementedError

    def account(self, filepath):
        raise NotImplementedError

    def date(self, filepath):
        return None

    def filename(self, filepath):
        return None

    def extract(self, filepath, existing=None):
        raise NotImplementedError

    def sort(self, entries):
        entries.sort(key=data.entry_sortkey)

    def deduplicate(self, entries, existing):
        # Only a repeat of the same source row is safe by default. Cross-file
        # identities belong to the application's native event hook.
        prior = {}
        for row in existing:
            if isinstance(row, data.Transaction) and not row.meta.get(DUPLICATE):
                prior[row.meta.get("filename"), row.meta.get("lineno")] = row
        for row in entries:
            if isinstance(row, data.Transaction):
                key = row.meta.get("filename"), row.meta.get("lineno")
                original = prior.get(key)
                if None not in key and original is not row and original == row:
                    row.meta[DUPLICATE] = original


def statement_route(filepath):
    """Reserved community names must never fall through to content sniffers."""
    name = Path(filepath).name.lower()
    match = re.match(r"^(csv_[a-z0-9_]+)-(?:acct-|[0-9]{4}-[0-9]{2}[.])", name)
    return match[1] if match else None


def candidates(importers, filepath):
    provider = statement_route(filepath)
    return [item for item in importers if getattr(item, "community_provider", None) == provider]


class _Identify:
    FILE_TOO_LARGE_THRESHOLD = FILE_TOO_LARGE_THRESHOLD

    class Error(ValueError):
        pass

    @staticmethod
    def identify(importers, filepath):
        matches = [imp for imp in candidates(importers, filepath) if imp.identify(filepath)]
        if not matches and statement_route(filepath):
            raise _Identify.Error("未找到与原件匹配的账单格式，请核对来源。")
        if len(matches) > 1:
            names = "".join(f"  {imp.name}\n" for imp in matches)
            raise _Identify.Error(names + "Document identified by more than one importer.")
        return matches[0] if matches else None


identify = _Identify()


def _section_key(group):
    filename, entries, account, _ = group
    days = [entry.date for entry in entries]
    return max(days, default=date.max), account, min(days, default=date.max), filename


class _Extract:
    DUPLICATE = DUPLICATE

    @staticmethod
    def extract_from_file(importer, filename, existing_entries):
        entries = importer.extract(filename, existing_entries) or []
        importer.sort(entries)
        return entries

    @staticmethod
    def sort_extracted_entries(extracted):
        extracted.sort(key=_section_key)

    @staticmethod
    def print_extracted_entries(extracted, output):
        from core.journal.parser import printer

        if not extracted:
            return
        # The mode line, section headings and blank lines are part of the
        # archived byte format, including for empty auxiliary documents.
        output.write(";; -*- mode: beancount -*-\n\n")
        for filename, entries, _account, _imp in extracted:
            output.write(f"**** {filename}\n\n")
            for entry in entries:
                duplicate = entry.meta.get(DUPLICATE)
                text = printer.format_entry(entry)
                if duplicate:
                    if hasattr(duplicate, "meta"):
                        source = duplicate.meta
                        output.write(f"; duplicate of {source['filename']}:{source['lineno']}\n")
                    text = indent(text, "; ")
                output.write(text + "\n")
            output.write("\n")

    def write_extracted_entries(self, extracted, target, *, newline=None):
        # A printer can fail after emitting the header. Publish only after
        # formatting, flushing and closing the complete staging file.
        target = Path(target)
        if target.is_symlink():
            raise ValueError("Output must not be a symbolic link.")
        stage = NamedTemporaryFile(mode="w", dir=target.parent, encoding="utf-8",
                                   newline=newline, delete=False)
        try:
            with stage:
                self.print_extracted_entries(extracted, stage)
            os.replace(stage.name, target)
        except BaseException:
            Path(stage.name).unlink(missing_ok=True)
            raise


extract = _Extract()


def _files(sources):
    for source in sources:
        if os.path.isdir(source):
            for folder, _, names in os.walk(source):
                for name in sorted(names):
                    yield os.path.join(folder, name)
        else:
            yield source


def _check_output(output, inputs):
    if output == "-":
        return
    path = Path(output)
    if path.is_symlink() or (path.exists() and any(path.samefile(src) for src in inputs)):
        raise click.ClickException("Output must not replace a source document.")


class Ingest:
    """The CLI and source-job pipe use the same run-local importers and hooks."""

    def __init__(self, importers, hooks=None):
        self.importers = list(importers)
        self.hooks = list(hooks or ())

        @click.group(name="import.py")
        def cli():
            """Identify source documents or extract journal entries."""

        sources = click.argument("src", nargs=-1, type=click.Path(exists=True, resolve_path=True))

        @cli.command(name="identify")
        @sources
        @click.option("-x", "--failfast", is_flag=True)
        @click.option("-v", "--verbose", is_flag=True)
        def identify_command(src, failfast, verbose):
            self._run(_files(src), failfast, verbose=verbose)

        @cli.command(name="extract")
        @sources
        @click.option("-o", "--output", type=click.Path(dir_okay=False), default="-")
        @click.option("-e", "--existing", type=click.Path(exists=True, dir_okay=False))

        @click.option("-r", "--reverse", is_flag=True, expose_value=False, hidden=True)
        @click.option("-x", "--failfast", is_flag=True)
        @click.option("-q", "--quiet", is_flag=True)
        def extract_command(src, output, existing, failfast, quiet):
            files = list(_files(src))
            _check_output(output, files + ([existing] if existing else []))
            entries = []
            if existing:
                from core.journal import loader
                entries, errors, _ = loader.load_file(existing)
                if errors:
                    raise click.ClickException("Cannot read existing journal.")
            self._run(files, failfast, output=output, existing=entries, quiet=quiet)

        self.cli = cli

    def __call__(self, *args, **kwargs):
        return self.cli.main(*args, **kwargs)

    def _run(self, files, failfast, *, output=None, existing=None, quiet=False, verbose=False):
        extracting = output is not None
        groups = []
        failed = False
        for filename in files:
            status = f"* {filename}"
            try:
                if os.path.getsize(filename) > FILE_TOO_LARGE_THRESHOLD:
                    if statement_route(filename):
                        raise identify.Error("账单文件过大，请核对原件。")
                    status += " ... SKIP"
                elif (imp := identify.identify(self.importers, filename)) is not None:
                    status += " ..."
                    if extracting:
                        entries = extract.extract_from_file(imp, filename, existing)
                        groups.append((filename, entries, imp.account(filename), imp))
                        status += " OK"
                    else:
                        status += f" OK\n  {imp.name}"
                        if verbose:
                            status += f"\n  {imp.account(filename)}"
            except Exception as exc:
                failed = True
                message = str(exc) if isinstance(exc, identify.Error) else f"{type(exc).__name__}: {exc}"
                status += "  ERROR\n" + indent(message, "  ")
            if not quiet:
                click.echo(status, err=extracting)
            if failed and failfast:
                break

        if extracting:
            extract.sort_extracted_entries(groups)
            # Extraction sees only the supplied journal. Deduplication sees
            # previous sections too; hooks see every section, even empty ones.
            for _, entries, _, imp in groups:
                imp.deduplicate(entries, existing)
                existing.extend(entries)
            for hook in self.hooks:
                groups = hook(groups, existing)
            if output == "-":
                extract.print_extracted_entries(groups, sys.stdout)
            elif not failed:
                extract.write_extracted_entries(groups, output)
        if failed:
            raise click.exceptions.Exit(1)
