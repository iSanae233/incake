import { fields, token, taggedRevision, unique, fail, type DecodeResult } from './decode'

interface NativeIdentity { provider: string; instance: string; event: string; native_id: string }
interface SourceRecordKey { record_id: string; source_instance_id: string; content_revision: string; native_identity?: NativeIdentity }
interface QueueItemKey { item_id: string; members: string[]; merge_version: string; content_revision: string }
interface VoucherKey { voucher_id: string; month: string; source: string; content_revision: string; queue_item_id: string | null }
 
interface IdentityManifest {
  schema: 'ledger.identity.v1'; producer_version: string; input_revision: string
  source_records: SourceRecordKey[]; queue_items: QueueItemKey[]; vouchers: VoucherKey[]
}
 
function lexical(a:string,b:string) {
  const left=[...a],right=[...b]
  for(let i=0;i<Math.min(left.length,right.length);i++){const d=left[i]!.codePointAt(0)!-right[i]!.codePointAt(0)!;if(d)return d}
  return left.length-right.length
}
export function decodeIdentityManifest(value: unknown): DecodeResult<IdentityManifest> {
  if (!fields(value, ['schema','producer_version','input_revision','source_records','queue_items','vouchers']) || value.schema !== 'ledger.identity.v1'
    || !token(value.producer_version) || !taggedRevision(value.input_revision) || !Array.isArray(value.source_records) || !Array.isArray(value.queue_items) || !Array.isArray(value.vouchers)) return fail('identity_manifest')
  const records: SourceRecordKey[] = [], queues: QueueItemKey[] = [], vouchers: VoucherKey[] = []
  for (const r of value.source_records) {
    if (!fields(r, ['record_id','source_instance_id','content_revision'], ['native_identity']) || !token(r.record_id) || !token(r.source_instance_id) || !taggedRevision(r.content_revision)) return fail('identity_manifest.source_records')
    const n = r.native_identity
    if (Object.hasOwn(r,'native_identity') && (!fields(n, ['provider','instance','event','native_id']) || ![n.provider,n.instance,n.event,n.native_id].every(token))) return fail('identity_manifest.native_identity')
    records.push({ record_id:r.record_id, source_instance_id:r.source_instance_id, content_revision:r.content_revision, ...(n !== undefined ? {native_identity:{...(n as unknown as NativeIdentity)}} : {}) })
  }
  if (!unique(records.map(r=>r.record_id))) return fail('identity_manifest.record_id')
  const recordIds = new Set(records.map(r=>r.record_id))
  for (const q of value.queue_items) {
    if (!fields(q, ['item_id','members','merge_version','content_revision']) || !token(q.item_id) || !token(q.merge_version) || !taggedRevision(q.content_revision) || !Array.isArray(q.members)
      || !q.members.length || !q.members.every(token) || !unique(q.members) || !q.members.every(id=>recordIds.has(id))) return fail('identity_manifest.queue_items')
    queues.push({item_id:q.item_id,members:[...q.members].sort(lexical),merge_version:q.merge_version,content_revision:q.content_revision})
  }
  if (!unique(queues.map(q=>q.item_id))) return fail('identity_manifest.item_id')
  const queueIds = new Set(queues.map(q=>q.item_id))
  for (const v of value.vouchers) {
    if (!fields(v, ['voucher_id','month','source','content_revision','queue_item_id']) || !token(v.voucher_id) || !token(v.month) || v.month.length!==7 || !/^\d{4}-(?:0[1-9]|1[0-2])$/.test(v.month) || v.month.startsWith('0000-') || !token(v.source) || !taggedRevision(v.content_revision)
      || !(v.queue_item_id === null || token(v.queue_item_id) && queueIds.has(v.queue_item_id))) return fail('identity_manifest.vouchers')
    vouchers.push({voucher_id:v.voucher_id,month:v.month,source:v.source,content_revision:v.content_revision,queue_item_id:v.queue_item_id})
  }
  if (!unique(vouchers.map(v=>v.voucher_id))) return fail('identity_manifest.voucher_id')
  return {ok:true,value:{schema:'ledger.identity.v1',producer_version:value.producer_version,input_revision:value.input_revision,source_records:records,queue_items:queues,vouchers}}
}
