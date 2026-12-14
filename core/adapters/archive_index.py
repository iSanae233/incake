"""Archive numbering, immutable receipts and reclaimed-version lookups."""
from pathlib import Path

from core.contracts import archive_paths
from core.adapters import archive_records, json_files, root_lock
from core.contracts.errors import CorrectionError
from core.contracts.period import MONTH, correction_month


INDEX='.versions.json'


def index_month(relative):
    """Only this exact managed control file is mutable beside sealed vN data."""
    parts=str(relative).replace('\\','/').split('/')
    return parts[1] if len(parts)==3 and parts[0]=='archives' and parts[2]==INDEX and MONTH.fullmatch(parts[1]) else None



def rollback_index(original,observed):
    """Restore all original rows while retaining numbers consumed by this run."""
    original=original or dict(max_allocated=0,versions={})
    observed=observed or original
    result=dict(max_allocated=max(original['max_allocated'],observed['max_allocated']),versions=dict(original['versions']))
    for name,row in observed['versions'].items():
        if name in result['versions']:continue
        if not archive_paths.is_archive_name(name) or int(name[1:])<=original['max_allocated']:
            raise ValueError('撤回版本的编号不合法，未覆盖控制索引')
        result['versions'][name]=dict(pinned=False,reclaimed=False,reclaimed_at=None,successful=False,
            allocated_at=row.get('allocated_at'),rolled_back_at=json_files.stamp())
    return result



def validate_index_append(root,backup,before,after):
    """Approved replay may append successful versions, never edit old rows."""
    sealed=set()
    for rel in before:
        parts=rel.split('/')
        if len(parts)>=4 and parts[0]=='archives' and MONTH.fullmatch(parts[1]) and archive_paths.is_archive_name(parts[2]):
            sealed.add('/'.join(parts[:3])+'/')
    prefixes=tuple(sealed)
    if {p:v for p,v in before.items() if p.startswith(prefixes)}!={p:v for p,v in after.items() if p.startswith(prefixes)}:
        raise ValueError('旧发行版本的完整文件集合发生变化，已停止重述')
    indexes={rel for rel in set(before)|set(after) if index_month(rel)}
    for rel in indexes:
        old=json_files.read_json(Path(backup)/rel)
        if old is None:old=_index(backup,index_month(rel))
        new=json_files.read_json(Path(root)/rel)
        if (not isinstance(new,dict) or not isinstance(new.get('versions'),dict)
                or type(new.get('max_allocated')) is not int or new['max_allocated']<old['max_allocated']):
            raise ValueError('报表版本控制索引发生无效变化，已停止重述')
        if any(new['versions'].get(name)!=row for name,row in old['versions'].items()):
            raise ValueError('既有版本的指定保留、创建信息或水位被改变，已停止重述')
        month=index_month(rel)
        for name,row in new['versions'].items():
            if name in old['versions']:continue
            if (not archive_paths.is_archive_name(name) or not old['max_allocated']<int(name[1:])<=new['max_allocated']
                    or row.get('pinned') or row.get('reclaimed')):
                raise ValueError('新增版本控制记录不符合单调分配规则')
            path=archive_paths.archive_dir(root,month,name)
            manifest=archive_records.load_manifest(path)
            if row.get('successful') is True:
                if (not manifest or manifest.get('month')!=month or manifest.get('archive')!=name
                        or manifest.get('watermark')!=row.get('watermark') or manifest.get('created_at')!=row.get('created_at')
                        or archive_records.verify(path)):
                    raise ValueError('新增版本的索引与完整归档不一致，已停止重述')
            elif manifest:
                raise ValueError('未成立的版本仍有可读归档，已停止重述')
    return indexes



def restore_index_values(root, backup, before, after):
    """Combine the original receipt rows with consumed numbers from this run."""
    values = {}
    for relative in set(before) | set(after):
        month = index_month(relative)
        if month:
            original = json_files.read_json(Path(backup)/relative) or _index(backup,month)
            values[relative] = rollback_index(original,json_files.read_json(Path(root)/relative))
    return values


def finish_index_restore(root, backup, values):
    """Remove only empty paths for withdrawn versions, then record high water."""
    for relative, value in values.items():
        month = index_month(relative)
        for name, row in value['versions'].items():
            path = archive_records.safe_archive_path(root, archive_paths.archive_dir(root,month,name))
            if row.get('successful') is not False or not path.exists() or (backup/'archives'/month/name).exists():
                continue
            descendants = list(path.rglob('*'))
            if any(item.is_file() or item.is_symlink() or (hasattr(item,'is_junction') and item.is_junction())
                   for item in descendants):
                raise ValueError('撤回版本目录仍有其他内容，未代删，请保留现场核查')
            for child in sorted(descendants,key=lambda item:len(item.parts),reverse=True):
                child.rmdir()
            path.rmdir()
    for relative, value in values.items():
        json_files.atomic_json(Path(root)/relative,value)



def _path(root,month):
    correction_month(month)
    return Path(root)/'archives'/month/INDEX



def _index(root,month):
    saved=json_files.read_json(_path(root,month),{})
    records=dict(saved.get('versions',{}));high=saved.get('max_allocated',0)
    for row in archive_records.list_archives(root,month):
        n=int(row['archive'][1:]);high=max(high,n)
        records.setdefault(row['archive'],dict(pinned=False,reclaimed=False,reclaimed_at=None,
                                               created_at=row['created_at'],watermark=row['watermark']))
        records[row['archive']].update(successful=True)
        records[row['archive']].setdefault('created_at',row['created_at'])
        records[row['archive']].setdefault('watermark',row['watermark'])
    return dict(max_allocated=high,versions=records)



def archive_receipt(root, month, archive):
    """Return an observed edition receipt, including reclaimed editions."""
    return _index(root, month)['versions'].get(archive) or {}


def assert_available(root,month,archive):
    correction_month(month)
    if not isinstance(archive,str) or not archive_paths.is_archive_name(archive):
        raise CorrectionError('请选择有效的报表版本','asof','not_found',404)
    item=_index(root,month)['versions'].get(archive)
    if item and item.get('reclaimed'):
        raise CorrectionError('这个旧报表版本已按保留策略回收，仍可查看更正记录。',
                              'asof','archive_reclaimed',410,month=month,archive=archive,
                              reclaimed_at=item['reclaimed_at'],href='/app/corrections')
    path=archive_paths.archive_dir(root,month,archive)
    if not path.is_dir() or not archive_records.load_manifest(path):
        raise CorrectionError('所选报表版本不存在或缺少完整归档。','asof','archive_missing',404)



def lock_version_updates(root):
    """Serialize mutable version controls and their archived file transitions."""
    return root_lock.locked_workspace(root)


def allocate(root,month):
    with lock_version_updates(root):
        doc=_index(root,month);doc['max_allocated']+=1
        n=doc['max_allocated']
        doc['versions']['v'+str(n)]=dict(pinned=False,reclaimed=False,reclaimed_at=None,
                                         allocated_at=json_files.stamp(),successful=False)
        json_files.atomic_json(_path(root,month),doc)
        return n



def reserve_exact(root,month,archive):
    """Reserve preview's predicted number; failed publication never reuses it."""
    with lock_version_updates(root):
        doc=_index(root,month);number=int(archive[1:])
        if number!=doc['max_allocated']+1:
            raise CorrectionError('报表版本水位已有变化，请重新预览','preview_token','preview_stale',409)
        doc['max_allocated']=number
        doc['versions'][archive]=dict(pinned=False,reclaimed=False,reclaimed_at=None,allocated_at=json_files.stamp(),successful=False)
        json_files.atomic_json(_path(root,month),doc)



def record_success(root,month,archive):
    with lock_version_updates(root):
        doc=_index(root,month)
        manifest=archive_records.load_manifest(archive_paths.archive_dir(root,month,archive))
        if not manifest:raise CorrectionError('报表归档尚未完整完成',code='archive_incomplete',status=409)
        doc['max_allocated']=max(doc['max_allocated'],int(archive[1:]))
        item=doc['versions'].setdefault(archive,{})
        item.update(successful=True,pinned=item.get('pinned',False),reclaimed=False,reclaimed_at=None,
                    created_at=manifest['created_at'],watermark=manifest['watermark'])
        json_files.atomic_json(_path(root,month),doc)

