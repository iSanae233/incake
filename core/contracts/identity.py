"""Identity values and shape/link checks. Values never grant trust or write access."""
from dataclasses import dataclass
from collections.abc import Mapping
import re

MANUAL_VOUCHER_ID = re.compile(r'^m-[0-9a-f]{8}$')

LEGACY_RESERVED_FIELDS=frozenset(('source_entry_id','source_month','source_original_revision','source_correction_revision'))
IDENTITY_SCHEMA='ledger.identity.v1'
_REVISION=re.compile(r'[A-Za-z][A-Za-z0-9_.-]*:[^\s]+\Z')
_MONTH=re.compile(r'(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])\Z')


@dataclass(frozen=True)
class NativeIdentity:
    provider: str
    instance: str
    event: str
    native_id: str

    def __post_init__(self):
        if any(not isinstance(v,str) or not v.strip() for v in self.key):
            raise ValueError('A native event identity requires explicit provider, instance, event and native ID')

    @property
    def key(self):
        return self.provider,self.instance,self.event,self.native_id


def _opaque(value,name):
    if not isinstance(value,str) or not value.strip():raise ValueError(name+' must be a nonempty opaque string')
    return value


def _revision(value):
    if not isinstance(value,str) or not _REVISION.fullmatch(value):raise ValueError('content_revision requires an algorithm identifier')
    return value


@dataclass(frozen=True)
class SourceRecordKey:
    record_id:str
    source_instance_id:str
    content_revision:str
    native_identity:tuple[str,str,str,str]|None=None
    def __post_init__(self):
        if self.native_identity is not None:
            if not isinstance(self.native_identity,tuple) or len(self.native_identity)!=4:raise ValueError('native identity requires four explicit values')
            for value in self.native_identity:_opaque(value,'native identity')
        _opaque(self.record_id,'record_id');_opaque(self.source_instance_id,'source_instance_id');_revision(self.content_revision)


@dataclass(frozen=True)
class QueueItemKey:
    item_id:str
    members:tuple[str,...]
    merge_version:str
    content_revision:str
    def __post_init__(self):
        _opaque(self.item_id,'item_id');_opaque(self.merge_version,'merge_version');_revision(self.content_revision)
        if isinstance(self.members,(str,bytes)) or not isinstance(self.members,(tuple,list)) or not self.members:raise ValueError('members must be a nonempty sequence')
        values=tuple(_opaque(v,'member') for v in self.members)
        if len(set(values))!=len(values):raise ValueError('duplicate queue member')
        object.__setattr__(self,'members',tuple(sorted(values)))


@dataclass(frozen=True)
class VoucherKey:
    voucher_id:str
    month:str
    source:str
    content_revision:str
    queue_item_id:str|None=None
    def __post_init__(self):
        _opaque(self.voucher_id,'voucher_id');_opaque(self.source,'source');_revision(self.content_revision)
        if not isinstance(self.month,str) or not _MONTH.fullmatch(self.month):raise ValueError('invalid voucher month')
        if self.queue_item_id is not None:_opaque(self.queue_item_id,'queue_item_id')


@dataclass(frozen=True)
class IdentityManifest:
    source_records:tuple[SourceRecordKey,...]
    queue_items:tuple[QueueItemKey,...]
    vouchers:tuple[VoucherKey,...]
    producer_version:str
    input_revision:str
    schema:str=IDENTITY_SCHEMA


def _shape(value,required,optional=()):
    if not isinstance(value,Mapping) or set(value)-set(required)-set(optional) or not set(required)<=set(value):raise ValueError('identity shape mismatch')


def validate_manifest(value):
    """Validate immutable reference integrity; this does NOT validate its producer."""
    _shape(value,('schema','source_records','queue_items','vouchers','producer_version','input_revision'))
    if value['schema']!=IDENTITY_SCHEMA:raise ValueError('unsupported identity schema')
    _opaque(value['producer_version'],'producer_version');_revision(value['input_revision'])
    for field in ('source_records','queue_items','vouchers'):
        if not isinstance(value[field],list):raise ValueError(field+' must be an array')
    sources=[]
    for row in value['source_records']:
        _shape(row,('record_id','source_instance_id','content_revision'),('native_identity',))
        if 'native_identity' in row:
            native=row['native_identity'];_shape(native,('provider','instance','event','native_id'))
            for key,val in native.items():_opaque(val,key)
        native_values=tuple(row['native_identity'][k] for k in ('provider','instance','event','native_id')) if 'native_identity' in row else None
        sources.append(SourceRecordKey(row['record_id'],row['source_instance_id'],row['content_revision'],native_values))
    queue=[]
    for row in value['queue_items']:
        _shape(row,('item_id','members','merge_version','content_revision'))
        queue.append(QueueItemKey(row['item_id'],row['members'],row['merge_version'],row['content_revision']))
    vouchers=[]
    for row in value['vouchers']:
        _shape(row,('voucher_id','month','source','content_revision','queue_item_id'))
        vouchers.append(VoucherKey(**row))
    for rows,key in [(sources,'record_id'),(queue,'item_id'),(vouchers,'voucher_id')]:
        ids=[getattr(row,key) for row in rows]
        if len(ids)!=len(set(ids)):raise ValueError('duplicate '+key)
    source_ids={row.record_id for row in sources};queue_ids={row.item_id for row in queue}
    if any(not set(row.members)<=source_ids for row in queue):raise ValueError('dangling source member')
    if any(row.queue_item_id is not None and row.queue_item_id not in queue_ids for row in vouchers):raise ValueError('dangling voucher queue item')
    return IdentityManifest(tuple(sources),tuple(queue),tuple(vouchers),value['producer_version'],value['input_revision'])


def reserved_raw_fields(meta):
    return frozenset(key for key in meta if key in LEGACY_RESERVED_FIELDS or isinstance(key,str) and key.startswith('ledger_identity_'))


def validate_legacy_overlay_link(meta,source_month,record):
    """Compare fields against a proof loaded by the source service, not an ID dict.

    This narrow value check returns no trusted token. The caller must still load
    real persisted evidence and check posted amounts/date/currency independently.
    """
    if not isinstance(meta,Mapping) or not isinstance(record,Mapping):raise ValueError('missing source proof')
    for field in LEGACY_RESERVED_FIELDS:
        if not isinstance(meta.get(field),str) or not meta[field]:raise ValueError('incomplete retained source identity')
    if (meta['source_month']!=source_month or record.get('source_month')!=source_month
            or record.get('entry_id')!=meta['source_entry_id']
            or record.get('source_revision')!=meta['source_original_revision']
            or record.get('revision')!=meta['source_correction_revision']):raise ValueError('retained source proof mismatch')


def reject_reserved(txns):
    """Raw input must not claim an identity issued by the application."""
    if any(reserved_raw_fields(t.meta or {}) for t in txns):
        from core.contracts.errors import CorrectionError
        raise CorrectionError('原始识别结果包含保留的更正身份字段，请核对原件后重新识别。',
                              code='source_identity_conflict', status=409)
