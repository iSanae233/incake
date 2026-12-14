import { fields, token, nullableToken, text, fail, type DecodeResult } from './decode'
export interface ReceiptExpectation { ledger:string;intent_id:string;command:string;target:{kind:string;id:string};execution_id:string|null }
type WriteEffect = 'financial'|'metadata'|'draft'|'preview'|'none'
interface Invalidation { domain:'queue'|'month'|'vouchers'|'corrections'|'reports'|'sources'|'accounts'|'policy'|'workspace'|'all';scope:string;revision:string }
export interface WriteReceipt { schema:'ledger.write.v1';ledger:string;intent_id:string;command:string;target:{kind:string;id:string};outcome:'accepted'|'committed'|'rejected';effect:WriteEffect;execution_id:string|null;revision:string|null;invalidations:Invalidation[];error:{code:string;detail:string;field:string|null}|null }
 
export function decodeWriteReceipt(value:unknown, expected:ReceiptExpectation):DecodeResult<WriteReceipt> {
  if(!fields(expected,['ledger','intent_id','command','target','execution_id']) || ![expected.ledger,expected.intent_id,expected.command].every(token) || !fields(expected.target,['kind','id']) || ![expected.target.kind,expected.target.id].every(token) || !nullableToken(expected.execution_id))return fail('receipt.expectation')
  if(!fields(value,['schema','ledger','intent_id','command','target','outcome','effect','execution_id','revision','invalidations','error']) || value.schema !== 'ledger.write.v1' || ![value.ledger,value.intent_id,value.command].every(token)
    || !fields(value.target,['kind','id']) || ![value.target.kind,value.target.id].every(token) || !nullableToken(value.execution_id) || !nullableToken(value.revision) || !Array.isArray(value.invalidations)
    || !['accepted','committed','rejected'].includes(value.outcome as string) || !['financial','metadata','draft','preview','none'].includes(value.effect as string))return fail('receipt')
  if(value.ledger!==expected.ledger || value.intent_id!==expected.intent_id || value.command!==expected.command || value.target.kind!==expected.target.kind || value.target.id!==expected.target.id || expected.execution_id!==null && value.execution_id!==expected.execution_id)return fail('receipt.association')
  for(const i of value.invalidations)if(!fields(i,['domain','scope','revision']) || !['queue','month','vouchers','corrections','reports','sources','accounts','policy','workspace','all'].includes(i.domain as string) || !token(i.scope) || !token(i.revision))return fail('receipt.invalidations')
  if(value.error!==null && (!fields(value.error,['code','detail','field']) || !token(value.error.code) || !text(value.error.detail) || !(value.error.field===null || text(value.error.field))))return fail('receipt.error')
  if(value.outcome==='accepted' && (!token(value.execution_id) || value.revision!==null || value.error!==null))return fail('receipt.accepted')
  if(value.outcome==='committed' && (!token(value.revision) || value.error!==null || ['financial','metadata'].includes(value.effect as string) && !value.invalidations.length))return fail('receipt.committed')
  if(value.outcome==='rejected' && (value.error===null || value.effect!=='none' || value.revision!==null || value.invalidations.length!==0))return fail('receipt.rejected')
  return {ok:true,value:structuredClone(value) as unknown as WriteReceipt}
}

export interface ReadObservation {schema:'ledger.read-observation.v1';ledger:string;target:{kind:string;id:string};revision:string;disposition:'present'|'deleted';covers:{intent_id:string;command:string;execution_id:string|null;revision:string}[]}
 
export function decodeReadObservation(value:unknown,expected:Pick<ReceiptExpectation,'ledger'|'target'>):DecodeResult<ReadObservation>{
  if(!fields(expected,['ledger','target']) || !token(expected.ledger) || !fields(expected.target,['kind','id']) || ![expected.target.kind,expected.target.id].every(token))return fail('observation.expectation')
  if(!fields(value,['schema','ledger','target','revision','disposition','covers']) || value.schema!=='ledger.read-observation.v1' || !token(value.ledger) || !fields(value.target,['kind','id']) || ![value.target.kind,value.target.id].every(token) || !token(value.revision) || !['present','deleted'].includes(value.disposition as string) || !Array.isArray(value.covers))return fail('observation')
  if(value.ledger!==expected.ledger || value.target.kind!==expected.target.kind || value.target.id!==expected.target.id)return fail('observation.association')
  for(const c of value.covers)if(!fields(c,['intent_id','command','execution_id','revision']) || ![c.intent_id,c.command,c.revision].every(token) || !nullableToken(c.execution_id))return fail('observation.covers')
  return {ok:true,value:structuredClone(value) as unknown as ReadObservation}
}
function coversCommit(receipt:WriteReceipt,revision:string,observation:ReadObservation){
  return observation.revision===revision || observation.covers.some(c=>c.intent_id===receipt.intent_id && c.command===receipt.command && c.execution_id===receipt.execution_id && c.revision===revision)
}


export function targetReadbackSatisfied(receipt:WriteReceipt,observation:ReadObservation):boolean{
  const decoded=decodeReadObservation(observation,{ledger:receipt.ledger,target:receipt.target})
  return receipt.outcome==='committed' && receipt.revision!==null && decoded.ok && coversCommit(receipt,receipt.revision,decoded.value)
}
export function invalidationReadbackSatisfied(receipt:WriteReceipt,invalidation:Invalidation,observation:ReadObservation):boolean{
  if(receipt.outcome!=='committed' || invalidation.domain==='all' || !receipt.invalidations.some(i=>i.domain===invalidation.domain && i.scope===invalidation.scope && i.revision===invalidation.revision))return false
  const decoded=decodeReadObservation(observation,{ledger:receipt.ledger,target:{kind:'read:'+invalidation.domain,id:invalidation.scope}})
  return decoded.ok && coversCommit(receipt,invalidation.revision,decoded.value)
}
