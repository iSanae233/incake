"""Verified Wise transaction-history CSV: funding evidence, never new cash."""
from collections import defaultdict
from datetime import datetime,date,timedelta
import csv,hashlib,json,re
from io import BytesIO, TextIOWrapper
from core.adapters.read_storage import FileReadStorage, file_ref
from core.contracts import request_memo
from core.contracts.storage_values import ReadChangedError, ReadKey, ReadProof, observed_dependencies as flatten_observations

_storage = FileReadStorage()
from pathlib import Path

from core.contracts.source_errors import SourceError
from core.domain import wise_funding_facts
from core.domain.wise_funding_facts import MISSING_TRUNCATED_CSV, complete_currencies, supplemental

from core.contracts.importer_versions import IMPORTER_VERSIONS

VERSION = IMPORTER_VERSIONS["wise_funding_csv"]
from core.contracts.source_formats import WISE_FUNDING_CSV_GLOB as PATTERN
from core.contracts.source_formats import WISE_UNVERIFIED_PREFIX as UNVERIFIED_PREFIX
REQUIRED={'ID','状态','方向','创建时间','完成时间','源费用金额','源费用货币',
          '目标费用金额','目标费用货币','源金额（扣除费用后）','源货币',
          '目标金额（扣除费用后）','目标货币'}
ENGLISH_HEADERS = {
    'Status': '状态', 'Direction': '方向',
    'Created on': '创建时间', 'Finished on': '完成时间',
    'Source fee amount': '源费用金额', 'Source fee currency': '源费用货币',
    'Target fee amount': '目标费用金额', 'Target fee currency': '目标费用货币',
    'Source name': '源名称', 'Source amount (after fees)': '源金额（扣除费用后）', 'Source currency': '源货币',
    'Target name': '目标名称', 'Target amount (after fees)': '目标金额（扣除费用后）', 'Target currency': '目标货币',
    'Exchange rate': '汇率', 'Reference': '参考', 'Batch': '批量', 'Created by': '创建者',
    'Category': '类别', 'Note': '备注',
}


def _canonical_headers(headers):

    canonical = [ENGLISH_HEADERS.get(field, field) for field in headers]
    if len(set(canonical)) != len(headers) or not REQUIRED.issubset(canonical):
        raise SourceError('Wise', '交易明细 CSV 列结构', 'protocol')
    return canonical


def read(path, *, storage=None):
    rows=[]
    try:
        storage = storage or _storage
        blob = storage.read_blob(file_ref(path))
        with TextIOWrapper(BytesIO(blob.data), encoding='utf-8-sig', newline='') as stream:
            reader=csv.DictReader(stream)
            reader.fieldnames = _canonical_headers(reader.fieldnames or [])
            seen=set()
            for line,row in enumerate(reader,2):
                if None in row or any(v is None for v in row.values()):
                    raise SourceError('Wise','交易明细 CSV 行结构','protocol')
                prefix,sep,resource=row['ID'].partition('-')
                created=completed=None
                try:
                    created=datetime.fromisoformat(row['创建时间'])
                    completed=datetime.fromisoformat(row['完成时间']) if row['完成时间'] else None
                except ValueError:pass
                if not sep or not resource or created is None:
                    raise SourceError('Wise','交易明细 CSV 来源身份或日期','protocol')
                if row['状态'] not in ('COMPLETED','REFUNDED'):continue
                item={'resource_type':prefix,'resource_id':resource,'state':row['状态'],
                      'direction':row['方向'],'created_at':created.isoformat(),
                      'completed_at':completed.isoformat() if completed else None,
                      'source_file':Path(path).name,'source_line':line}
                if prefix=='CARD_TRANSACTION':
                    item['provided_rate']=row.get('汇率','')
                    if item['direction'] not in ('IN','OUT') or completed is None:
                        raise SourceError('Wise','卡交易 CSV 方向或日期','protocol')
                    for key,amount_key,currency_key in (
                        ('source_net','源金额（扣除费用后）','源货币'),('source_fee','源费用金额','源费用货币'),
                        ('target_net','目标金额（扣除费用后）','目标货币'),('target_fee','目标费用金额','目标费用货币')):
                        if key.endswith('_fee') and not row[amount_key].strip():
                            item[key]={'amount':None,'currency':row[currency_key]}
                            continue
                        n=wise_funding_facts.number(row[amount_key].replace(',',''))
                        ccy=row[currency_key]
                        if n<0 or (n and not re.fullmatch('[A-Z]{3}',ccy)):
                            raise SourceError('Wise','卡交易 CSV 金额或币种','protocol')
                        item[key]={'amount':wise_funding_facts.money(n),'currency':ccy}
                    if not all(re.fullmatch('[A-Z]{3}',item[k]['currency']) for k in ('source_net','target_net')):
                        raise SourceError('Wise','卡交易 CSV 出资币种','protocol')
                else:
                    item['context_only']=True
                    item['raw_context']=dict(row)
                value={k:v for k,v in item.items() if k not in ('source_file','source_line')}
                fingerprint=wise_funding_facts.revision(value)
                if fingerprint in seen:
                    raise SourceError('Wise','同一 CSV 内有无法区分的重复出资行')
                seen.add(fingerprint)
                rows.append(item)
        if not storage.valid(blob.proof):
            raise ReadChangedError('Wise CSV changed during parsing: ' + str(path))
    except ReadChangedError:
        raise
    except (OSError,UnicodeError,csv.Error):
        raise SourceError('Wise','交易明细 CSV 读取','protocol') from None
    return rows


def _identity(row):
    return (row['resource_type'], row['resource_id'], row['direction'], row['created_at'],
            row['completed_at'], (row.get('source_net') or {}).get('currency'))


def _collect(root, *, strict, storage=None):
    storage = storage or _storage
    with request_memo.capture() as observed:
        result = _collect_files(root, strict=strict, storage=storage)
    # An incomplete factory closure forbids persistent reuse, not validation of
    # facts already observed (including an earlier file in a multi-file read).
    proof = ReadProof(ReadKey('wise.csv.collect'), flatten_observations(observed),
                      'wise.csv.collect', False)
    if not storage.valid(proof):
        raise ReadChangedError('Wise CSV inputs changed during collection: ' + str(root))
    return result


def _collect_files(root, *, strict, storage):
    if root is None:
        return [], {}, {}
    unique = {}
    identities = {}
    invalid = {}
    conflicts = defaultdict(set)
    # Glob paths belong to the physical base bound BEFORE enumeration. Project
    # onto the caller's original spelling; resolving root again could hide a
    # symlink rebind or give relative_to an unrelated base.
    root_ref = file_ref(root, root=root)
    matches = storage.expand_glob(root_ref, PATTERN).matches
    paths = [Path(root) / Path(match.path).relative_to(root_ref.physical_path) for match in matches]
    for path in sorted(paths):
        try:
            rows = read(path, storage=storage)
        except SourceError:
            if strict:
                raise
            try:
                blob = storage.read_blob(file_ref(path, root=root))
                if not storage.valid(blob.proof):
                    raise ReadChangedError('Invalid Wise CSV changed while hashing: ' + str(path))
                invalid[path] = hashlib.sha256(blob.data).hexdigest()
            except ReadChangedError:
                raise
            except OSError:
                invalid[path] = 'unreadable'
            continue
        for row in rows:
            value={k:v for k,v in row.items() if k not in ('source_file','source_line')}
            fingerprint=wise_funding_facts.revision(value)
            identity = _identity(row)
            if not row.get('context_only') and identity in identities and identities[identity]!=fingerprint:
                if strict:
                    raise SourceError('Wise','多个 CSV 的同一出资来源冲突')
                conflicts[identity].update((identities[identity], fingerprint))
            identities[identity]=fingerprint
            unique.setdefault(fingerprint,row)
    return [row for row in unique.values() if _identity(row) not in conflicts], invalid, conflicts


def load(root, *, storage=None):
    rows, _, _ = _collect(root, strict=True, storage=storage)
    return rows


def _window(month):
    y,m=map(int,month.split('-'));start=date(y,m,1)-timedelta(days=1)
    end=date(y+(m==12),m%12+1,1)+timedelta(days=1)
    return start, end


def _dependencies(rows, month):
    start, end = _window(month)
    rows=[{k:v for k,v in r.items() if k not in ('source_file','source_line')}
          for r in rows if start<=datetime.fromisoformat(r['created_at']).date()<end]
    return {'@wise_funding/csv/'+month:wise_funding_facts.revision(sorted(rows,key=wise_funding_facts.revision))} if rows else {}


def input_dependencies(root, month, *, storage=None):
    return _dependencies(load(root, storage=storage), month)


def observed_dependencies(root, month, *, storage=None):
    """Read-side comparison only. Unverified evidence never supplies funding."""
    from core.contracts import request_memo
    rows, invalid, conflicts = request_memo.memo(
        'wise-csv-observation', (str(root), id(storage) if storage is not None else None),
        lambda: _collect(root, strict=False, storage=storage))
    result = _dependencies(rows, month)
    start, end = _window(month)
    issues = {
        # A malformed file has no provable transaction dates. Bind it to the
        # upload month. Any previously verified rows it supplied will also
        # disappear from the older month's observed dependency digest.
        'invalid': sorted((path.name, digest) for path, digest in invalid.items() if path.parent.name == month),
        'conflicts': sorted(wise_funding_facts.revision([identity, sorted(fingerprints)])
                            for identity, fingerprints in conflicts.items()
                            if start <= datetime.fromisoformat(identity[3]).date() < end),
    }
    if any(issues.values()):
        result[UNVERIFIED_PREFIX + month] = wise_funding_facts.revision(issues)
    return result
