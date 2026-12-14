"""Archive retirement controls, version transitions and bounded retry receipts."""
import hashlib
import os
from pathlib import Path
import shutil

from core import read_context
from core.adapters import archive_index, archive_records, json_files, refund_archive, root_lock
from core.adapters.legacy_read_identity import root_key as workspace_key
from core.contracts import archive_paths
from core.contracts.errors import CorrectionError
from core.contracts.legacy_hash import correction_digest
from core.contracts.period import MONTH, correction_month


STATE = 'archives/.retention-state.json'
TRASH = 'archives/.retention-trash'
RETRIES = 'corrections/retention-retries.json'
lock = archive_index.lock_version_updates
archives = archive_records.list_archives
versions = archive_index._index


def indexed_months(root):
    return {path.parent.name for path in (Path(root)/'archives').glob('????-??/'+archive_index.INDEX)
            if MONTH.fullmatch(path.parent.name)}


def pending(root):
    return json_files.read_json(Path(root)/STATE,{})


def retry_receipts(root):
    return json_files.read_json(Path(root)/RETRIES,{})


def _locked_root(root):
    physical = Path(root).resolve()
    if not root_lock.is_held(os.path.normcase(str(physical))):
        raise CorrectionError('报表版本操作缺少当前账本的写锁。',code='invalid_execution_ticket',status=409)
    return physical


def save_pending(root, state):
    json_files.atomic_json(_locked_root(root)/STATE,state)


def save_retries(root, receipts):
    json_files.atomic_json(_locked_root(root)/RETRIES,receipts)


def pin(root, month, name, pinned):
    root = _locked_root(root)
    archive_index.assert_available(root,month,name)
    document = versions(root,month)
    document['versions'][name]['pinned'] = pinned
    json_files.atomic_json(archive_index._path(root,month),document)


def _physical_path(path):
    # The root and generated components are already canonical. An alias in any
    # ancestor could otherwise redirect owned trash or sidecar cleanup.
    if path.resolve() != path:
        raise CorrectionError('回收路径与实际账本位置不一致。', code='retention_path_invalid', status=409)
    return path


def _verify_retiring_edition(directory, month, name, row, *, receipted=False):
    manifest_path = directory / archive_paths.MANIFEST
    if receipted:
        if manifest_path.is_symlink():
            raise CorrectionError('已回收版本的清单位置无效。', code='retention_path_invalid', status=409)
        if not manifest_path.exists():
            # rmtree may already have removed the manifest after the index commit.
            return
        with read_context.fresh():
            manifest = archive_records.load_manifest(directory)
    else:
        try:
            manifest, _ = archive_records.read_verified_edition(directory)
        except archive_paths.ArchiveError as exc:
            raise CorrectionError('旧版本校验未通过，未进行回收。', code='archive_corrupt', status=409) from exc
    if (not manifest or manifest.get('month') != month or manifest.get('archive') != name
            or manifest.get('watermark') != row['watermark']
            or (row.get('created_at') is not None and manifest.get('created_at') != row['created_at'])):
        raise CorrectionError('磁盘上的归档与已核对版本不一致，未进行回收。',
                              code='retention_version_changed', status=409)


def reclaim(root, month, name, watermark):
    """Move one exact retained edition to owned trash and advance its index once."""
    root = _locked_root(root)
    correction_month(month)
    source = _physical_path(archive_paths.archive_dir(root, month, name))
    trash = _physical_path(root / TRASH / month / name)
    context = _physical_path(root / 'archive_context' / month / name)
    document = versions(root, month)
    row = document['versions'].get(name)
    if name == archive_records.latest_archive(root, month) or row and row.get('pinned'):
        return
    if not watermark or row is None or row.get('watermark') != watermark:
        raise CorrectionError('归档版本与已核对的回收依据不一致，未进行回收。',
                              code='retention_version_changed', status=409)
    if row.get('reclaimed'):
        if source.exists():
            raise CorrectionError('已回收版本的归档路径重新出现，未进行清理。',
                                  code='retention_version_changed', status=409)
        if trash.exists():
            _verify_retiring_edition(trash, month, name, row, receipted=True)
    else:
        if source.exists():
            if trash.exists():
                raise OSError('Previous retention removal is incomplete')
            _verify_retiring_edition(source, month, name, row)
            trash.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, trash)
        elif trash.exists():
            _verify_retiring_edition(trash, month, name, row)
        else:
            raise CorrectionError('旧归档文件缺失，不能当作已回收。', code='archive_missing', status=409)
        row.update(reclaimed=True, reclaimed_at=json_files.stamp(), pinned=False)
        json_files.atomic_json(archive_index._path(root, month), document)
    if trash.exists():
        shutil.rmtree(_physical_path(trash))
    if context.exists():
        shutil.rmtree(_physical_path(context))


def freeze_comparison(root, month, archive, content):
    """Publish the verified comparative evidence while retiring an edition."""
    root = _locked_root(root)
    archive_index.assert_available(root, month, archive)
    manifest = archive_paths.archive_dir(root, month, archive) / archive_paths.MANIFEST
    document = dict(manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
                    content_sha256=correction_digest(content), content=content)
    json_files.atomic_json(archive_paths.comparison_path(root, month, archive), document)


def discard_comparison(root, month, archive):
    root = _locked_root(root)
    archive_paths.comparison_path(root, month, archive).unlink(missing_ok=True)


def extend_refund_proofs(root,month,archive):
    return refund_archive.extend_proofs(_locked_root(root),month,archive)
