""
from core.adapters.month_inventory import known_months
from pathlib import Path
import shutil

from core.contracts.errors import CorrectionError
from core.contracts.operation_paths import UPLOAD_MANIFEST, VOUCHER_ANNOTATIONS


_ORIGINAL_EXTENSIONS = frozenset({'.pdf', '.csv', '.xlsx', '.xls', '.jpg', '.jpeg', '.png', '.webp'})


def _input_files(root):
    from core.adapters import archive_ledger

    declared = set(archive_ledger.inputs_for_months(root, known_months(root)))
    rels = set(declared)
    for pattern in ('evidence/n26-transfer-links/*.json', 'review/*.yaml', 'reports/**/*', 'archives/**/*', 'archive_context/**/*'):
        rels.update(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file()
                    and '.retention-trash' not in p.parts and not p.name.endswith('.part'))
    from core.n26_binding import BINDING_FILE
    for name in ('config/accounts-registry.yaml', BINDING_FILE):
        if (root / name).is_file():
            rels.add(name)
    rels.update(p.relative_to(root).as_posix() for p in (root / 'evidence/interim-state').glob('*.json')
                if p.is_file())

    result = {}
    for rel in sorted(rels):
        path = _candidate_input(root, rel)
        if rel not in declared and path.relative_to(root).as_posix() not in rels:
            raise CorrectionError('候选输入的实际文件不在归档和核对清单内。',
                                  code='source_path_invalid', status=409)
        result[rel] = path
    return result


def input_file_names(root):
    root = Path(root).resolve()
    return list(_input_files(root))


def _candidate_input(root, rel, original_period=None):
    from core.adapters.beancount_read import ArchiveInputError, portable_input

    try:
        path = portable_input(root, root / rel)
    except ArchiveInputError:
        raise CorrectionError('候选输入超出当前账本范围或包含受保护文件。',
                              code='source_path_invalid', status=409) from None
    if not path.is_file():
        raise CorrectionError('候选输入无法定位到实际文件。',
                              code='source_path_invalid', status=409)
    if original_period is not None:
        if (path.parent != root / 'imports' / original_period
                or (path.name != UPLOAD_MANIFEST and path.suffix.lower() not in _ORIGINAL_EXTENSIONS)):
            raise CorrectionError('原始账单引用超出当前账本范围，请核查来源。',
                                  code='source_path_invalid', status=409)
    return path


def copy_inputs(root, dst, *, require_ledger=True):
    """Copy only reviewed inputs and originals to an independent candidate."""
    root, dst = Path(root).resolve(), Path(dst).resolve()
    inputs = _input_files(root)
    if (root / VOUCHER_ANNOTATIONS).is_file():
        annotation = _candidate_input(root, VOUCHER_ANNOTATIONS)
        if annotation != root / VOUCHER_ANNOTATIONS:
            raise CorrectionError('候选账本的备注输入位置无法核实。',
                                  code='source_path_invalid', status=409)
        inputs[VOUCHER_ANNOTATIONS] = annotation

    # Approved source-backed facts are revalidated by the ordinary close chain.
    # The candidate needs those raw statements and prior upload inventories.
    for month in known_months(root):
        source = root / 'imports' / month
        if not source.is_dir():
            continue
        for path in source.iterdir():
            if path.is_file() and (path.suffix.lower() in _ORIGINAL_EXTENSIONS or path.name == UPLOAD_MANIFEST):
                rel = path.relative_to(root).as_posix()
                inputs[rel] = _candidate_input(root, rel, month)

    plan = []
    for rel, path in sorted(inputs.items()):
        target = dst / rel
        if not target.is_relative_to(dst) or target.resolve() != target:
            raise CorrectionError('候选文件位置不属于指定目录。',
                                  code='source_path_invalid', status=409)
        plan.append((path, target))

    for path, target in plan:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    if require_ledger and not (dst / 'main.bean').is_file():
        raise CorrectionError('账本尚未建立，无法预览更正', code='ledger_missing', status=409)
