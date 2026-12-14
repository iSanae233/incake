"""Independent financial archive inputs and the legacy wire stamp."""
import re
from pathlib import Path

from core.adapters.beancount_read import ArchiveInputError, BeancountReadAdapter, portable_input
from core.adapters.material_prior_error_records import PATH as MATERIAL_PRIOR_ERRORS


# The tuple and ordering are the frozen basis of legacy receipts.
SIG_FILES = (
    "main.bean",
    "accounts.bean",
    "opening.bean",
    "prices.bean",
    "config/policy.yaml",
    "config/policy-changes.yaml",
    "config/rules.yaml",
    "config/durables.yaml",
    "config/setup.yaml",
    "config/reporting.yaml",
    "config/accounting-engine.yaml",
    "config/initialization.json",
    "config/dividend-tax.yaml",
    "evidence/approved-financial-facts.yaml",
    "evidence/ibkr-tax-source.json",
    "evidence/wise-original-currency.yaml",
    "evidence/wise-funding.yaml",
    "evidence/investment-rewards.yaml",
    "evidence/manual-source-links.yaml",
    "evidence/source-corrections.yaml",
    "evidence/correction-reference-anchors.json",
    "evidence/correction-voucher-proofs.json",
)
SIG_GLOBS = ("ledger/**/*.bean", "ledger/source-extraction/*.json",
             "imports/*/wise-funding-*.csv", "evidence/approved-restatements/*.json")

# Policy and evidence used by frozen replay, outside Beancount's include closure.
# This inventory can evolve without changing the legacy receipt basis.
_ARCHIVE_SUPPORT_FILES = (
    "accounts.bean",
    "opening.bean",
    "prices.bean",
    "config/policy.yaml",
    "config/policy-changes.yaml",
    "config/rules.yaml",
    "config/durables.yaml",
    "config/setup.yaml",
    "config/reporting.yaml",
    "config/accounting-engine.yaml",
    "config/initialization.json",
    "config/dividend-tax.yaml",
    "evidence/approved-financial-facts.yaml",
    "evidence/ibkr-tax-source.json",
    "evidence/wise-original-currency.yaml",
    "evidence/wise-funding.yaml",
    "evidence/investment-rewards.yaml",
    "evidence/manual-source-links.yaml",
    "evidence/source-corrections.yaml",
    "evidence/correction-reference-anchors.json",
    "evidence/correction-voucher-proofs.json",
    MATERIAL_PRIOR_ERRORS,
)
_ARCHIVE_EVIDENCE_GLOBS = ("ledger/source-extraction/*.json",
                           "imports/*/wise-funding-*.csv", "evidence/approved-restatements/*.json")
_EXTRACTED_MONTH = re.compile(r'extracted-[0-9]{4}-(?:0[1-9]|1[0-2])\.bean')
_archive_reader = BeancountReadAdapter()


def archive_inputs(root, months, *, candidate_layout=False):
    root = Path(root)
    months = tuple(months)
    declared, uncertain = _archive_reader.archive_inputs(root)
    paths = set(declared)
    reviews = (f'review/{month}.yaml' for month in months)
    for name in (*_ARCHIVE_SUPPORT_FILES, 'config/deleted-accounts.yaml', *reviews):
        if (root / name).is_file():
            paths.add(name)
    for pattern in _ARCHIVE_EVIDENCE_GLOBS:
        paths.update(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file())
    paths.update(_statement_inputs(root, months, candidate_layout=candidate_layout))


    from core.adapters.review_queue_file import load_queue
    from core.contracts.month_files import reconciliation_path, statement_method_path
    from core.contracts.source_evidence import attempt_path
    from core.community_statements import BINDING_FILE as community_bindings
    physical = root.resolve()
    if candidate_layout and (root / community_bindings).is_file():
        paths.add(community_bindings)
    for month in months:
        proofs = [file for file in (reconciliation_path(root, month), statement_method_path(root, month))
                  if file.exists() or file.is_symlink()]
        if proofs:
            for name in ("config/accounts-registry.yaml", community_bindings, "config/wallet-funding.json",
                         f"evidence/wallet-choices/{month}.json"):
                if (root / name).is_file():
                    proofs.append(root / name)
            if candidate_layout and attempt_path(root, month).is_file():
                proofs.append(attempt_path(root, month))
            for file in proofs:
                relative = file.relative_to(root)
                if (file.resolve() != physical / relative or not file.is_file()
                        or file.stat().st_nlink != 1):
                    raise ArchiveInputError("账户核对资料不属于本账本，请核对后重试。")
                paths.add(relative.as_posix())
        review = load_queue(root, month)
        if review.get('transfer_bridges'):
            extra = ['config/accounts-registry.yaml']
            if review.get('n26_statement_present'):
                extra += ['config/n26-statement.json', f'evidence/n26-transfer-links/{month}.json']
            paths.update(name for name in extra if (root / name).is_file())
    if candidate_layout or uncertain:
        # Keep the old retained layout when a native declaration leaves
        # unknown inputs. Recognition and professional replay can need it.
        paths.update(p.relative_to(root).as_posix() for p in root.glob("ledger/**/*.bean") if p.is_file())
    else:
        # Extracted evidence is deliberately outside Beancount's booked
        # include tree. Posted-voucher replay and source linkage read it.
        ledger = root / 'ledger'
        # The issued month file also admits an empty period, even on old roots
        # that omit this file from the include tree.
        for month in months:
            empty_month = ledger / month[:4] / (month[5:] + '.bean')
            if empty_month.is_file():
                paths.add(empty_month.relative_to(root).as_posix())
        if ledger.is_dir():
            paths.update(p.relative_to(root).as_posix() for p in ledger.iterdir()
                         if _EXTRACTED_MONTH.fullmatch(p.name) and p.is_file())
        # Frozen measurement replay may explicitly inspect these carry files,
        # even where an older main.bean has no include for them yet.
        paths.update(f'ledger/{name}.bean' for name in ('depreciation','fairvalue','fxreval')
                     if (ledger / f'{name}.bean').is_file())
    for name in paths:
        portable_input(physical, root / name)
    return sorted(paths)


def _csv_evidence(root, month, provider, name, expected, candidate_layout):
    from core.community_statements import BINDING_FILE
    from core.contracts.operation_paths import UPLOAD_MANIFEST
    from core.source_evidence import file_digest

    # The stored source identity and exact digest select the original. A
    # catalog update must never reinterpret a frozen statement on replay.
    if (not re.fullmatch(r'csv_[a-z][a-z0-9_]*', provider)
            or not re.fullmatch(re.escape(provider) + r'-acct-[0-9]{4,}-' + re.escape(month) + r'[.]csv', name)):
        raise ArchiveInputError('CSV 账单与归档来源不符。')
    original = root / 'imports' / month / name
    if (portable_input(root, original) != original or not original.is_file()
            or file_digest(original) != expected):
        if not candidate_layout:
            raise ArchiveInputError('已采用的 CSV 原件已变化，请核对后再归档。')
        return
    yield original.relative_to(root).as_posix()
    for dep in (BINDING_FILE, 'config/accounts-registry.yaml', f'imports/{month}/{UPLOAD_MANIFEST}'):
        if (root / dep).is_file():
            yield dep
        elif not candidate_layout:
            raise ArchiveInputError('已采用 CSV 账单的绑定或回执缺失。')


def _statement_inputs(root, months, *, candidate_layout):
    from core.adapters.extract_sections import extracted_sources, read_extract_trailer
    from core.contracts.source_formats import wise_statement_period
    from core.source_evidence import file_digest, read_index

    physical = root.resolve()
    for month in months:
        index = read_index(physical, month)
        if index is not None:
            from core.n26_binding import BINDING_FILE
            for row in index["sources"].values():
                if row["descriptor"].get("community_csv"):
                    desc = row["descriptor"]
                    name = f"{desc['channel_id']}-{desc['account_id']}-{month}.csv"
                    groups = row['groups']
                    if (len(groups) != 1 or groups[0].get('name') != name or
                            (groups[0].get('statement_summary') or {}).get('file_sha256') != row['inputs'].get(name)):
                        raise ArchiveInputError('CSV 账单与归档来源不符。')
                    yield from _csv_evidence(physical, month, desc['channel_id'], name,
                                             row['inputs'].get(name), candidate_layout)
                    continue
                if row["descriptor"]["channel_id"] != "n26":
                    continue
                name = f"n26-{month}.pdf"
                original = physical / "imports" / month / name
                binding = physical / BINDING_FILE
                if (portable_input(physical, original) == original and original.is_file()
                        and file_digest(original) == row["inputs"].get(name)
                        and portable_input(physical, binding) == binding and binding.is_file()):
                    yield original.relative_to(physical).as_posix()
                    yield BINDING_FILE
                    links = f"evidence/n26-transfer-links/{month}.json"
                    if (physical / links).is_file():
                        yield links
                    registry = "config/accounts-registry.yaml"
                    if (physical / registry).is_file():
                        yield registry
                elif not candidate_layout:
                    raise ArchiveInputError("已采用的 N26 月结单或账户绑定已变化，请核对后再归档。")
            adopted = {name: sha for row in index["sources"].values()
                       if row["descriptor"]["channel_id"] == "wise"
                       for name, sha in row["inputs"].items() if wise_statement_period(name)}
        else:
            # A legacy directory snapshot can include unrecognized uploads.
            # Only a native statement section proves this importer ran.
            extraction = physical / "ledger" / f"extracted-{month}.bean"
            trailer = read_extract_trailer(extraction) or {}
            if any(name.startswith('csv_') for name in trailer.get('inputs', {})):
                from core.application.extraction_versions import read_manifest
                manifest = read_manifest(extraction) or {}
                for name, provider in manifest.get('sources', {}).items():
                    if provider.startswith('csv_'):
                        yield from _csv_evidence(physical, month, provider, name,
                                                 trailer['inputs'].get(name), candidate_layout)
            adopted = {name: sha for name, sha in (trailer.get("inputs") or {}).items()
                       if wise_statement_period(name)}
            if adopted and not any(wise_statement_period(name) for _, name in extracted_sources(extraction)):
                adopted = {}
        for name, expected in adopted.items():
            path = physical / "imports" / month / name
            if portable_input(physical, path) == path and path.is_file() and file_digest(path) == expected:
                yield path.relative_to(physical).as_posix()
            elif not candidate_layout:
                raise ArchiveInputError("已采用的 Wise 期间结单已变化，请更新识别后再归档。")


def legacy_signature(root):
    """Compatibility watermark for preexisting callers and persisted capabilities.

    数据根的 stat 签名：((相对路径, mtime_ns, size), ...) 有序元组。

    文件缺失也要留痕（mtime/size 记 -1），否则「新建 prices.bean」这类
    从无到有的变化会被当成没变化。
    """
    root = Path(root)
    parts = []
    for rel in SIG_FILES:
        p = root / rel
        try:
            st = p.stat()
            parts.append((rel, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((rel, -1, -1))
    for pattern in SIG_GLOBS:
        for p in sorted(root.glob(pattern)):
            if not p.is_file():
                continue
            st = p.stat()
            parts.append((p.relative_to(root).as_posix(),
                          st.st_mtime_ns, st.st_size))
    from core.adapters.publication_records import generation as epoch
    generation=epoch(root,parent=False)
    if generation:parts.append(('!publication_epoch',int(generation,16),0))
    return tuple(parts)
