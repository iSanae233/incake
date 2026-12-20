import { ApiError } from './errors'
import { invalidateReads } from './readCache'
import { directoryPath } from './statementFormats'
import type { ManagedProduct } from './accountRegistration'
import { postForm } from './transport'

export type FirstStatement = {
  format_id:string; digest:string; product:ManagedProduct; name:string; file:File
  encoding:string; decimal:string; month?:string; currency?:string; confirmed?:'yes'
} | { channel:string; file:File; name:string; tail?:string; transfer_tail?:string; month?:string; currency?:string }
export type StatementLine = { row:number; booking_date:string; description?:string; currency:string; account_delta:string }
export type FirstTotal = { currency:string; transaction_count:number; inflow:string; outflow:string }
type Summary = {
  currency:string|null; transaction_count:number; currency_totals?:FirstTotal[]
  inflow?:string; outflow?:string; outside_month_count?:number
  file_sha256?:string; format_id?:string; mapping_sha256?:string
}
type Result = {
  month:string; name:string; product:ManagedProduct; currency_mode:'single'|'multi'
  currencies:string[]; statement_summary:Summary
}
export type FirstPreview = Result & {
  preview_token:string; months:string[]; can_save:boolean; entries:StatementLine[]
  identity_hint?:string|null; header?:string[]|null
  format_conflicts?:{format_id:string;name:string;fields:string[]}[]
}

const bad=()=>new ApiError(502,'无法核实账单结果，请重新核对。')
const amount=(v:unknown)=>typeof v==='string'&&/^-?\d+(?:\.\d+)?$/.test(v)
const month=(v:string)=>/^\d{4}-(0[1-9]|1[0-2])$/.test(v)
function form(data:FirstStatement){
  const body=new FormData()
  for(const [key,value] of Object.entries(data))if(value!=null)body.set(key,value)
  return body
}
export function currencyTotals(result:Result):FirstTotal[]{
  const s=result.statement_summary
  return result.currency_mode==='multi'?s.currency_totals??[]:
    [{currency:s.currency!,transaction_count:s.transaction_count,inflow:s.inflow!,outflow:s.outflow!}]
}

export async function readFirst(data:FirstStatement){
  const r=await postForm<FirstPreview>(directoryPath+'/registration-preview',form(data),()=>{})
  const s=r?.statement_summary
  if(!s||!r.can_save||!r.preview_token||!month(r.month)||r.name!==data.name||r.product!==('channel' in data?'deposit':data.product)
    ||(data.month&&r.month!==data.month)||!Array.isArray(r.months)||!r.months.every(month)||!r.months.includes(r.month)
    ||!Array.isArray(r.currencies)||!r.currencies.length||!r.currencies.every(c=>/^[A-Z]{3}$/.test(c))
    ||new Set(r.currencies).size!==r.currencies.length||r.currency_mode!==(r.currencies.length>1?'multi':'single')
    ||('format_id' in data&&s.format_id&&s.format_id!==data.format_id)||s.currency!==(r.currencies.length>1?null:r.currencies[0])
    ||(data.currency&&data.currency!==s.currency)||!Array.isArray(r.entries)||!r.entries.length||r.entries.length!==s.transaction_count
    ||r.entries.some(e=>!e.booking_date.startsWith(r.month+'-')||!amount(e.account_delta)||!r.currencies.includes(e.currency))
    ||(r.identity_hint!=null&&!/^\*{4}[^\r\n]{4}$/u.test(r.identity_hint))
    ||(r.format_conflicts!=null&&(!Array.isArray(r.format_conflicts)||r.format_conflicts.some(c=>!c.format_id||!Array.isArray(c.fields)))))throw bad()
  const totals=currencyTotals(r)
  const counts=new Map<string,number>()
  for(const row of r.entries)counts.set(row.currency,(counts.get(row.currency)??0)+1)
  if(!totals.length||new Set(totals.map(t=>t.currency)).size!==totals.length
    ||totals.some(t=>!amount(t.inflow)||!amount(t.outflow)||!r.currencies.includes(t.currency)
      ||(counts.get(t.currency)??0)!==t.transaction_count)
    ||totals.reduce((n,t)=>n+t.transaction_count,0)!==s.transaction_count)throw bad()
  return r
}

export async function acceptFirst(data:FirstStatement,preview:FirstPreview,ack:boolean){
  const body=form(data)
  body.set('preview_token',preview.preview_token)
  if(preview.format_conflicts?.length){
    if(!ack||!('format_id' in data))throw new ApiError(400,'请核对收支方向。')
    body.set('confirm_format_id',data.format_id)
  }
  const r=await postForm<Result&{account_id:string}>(directoryPath+'/registration-confirm',body,()=>{})
  const s=preview.statement_summary
  if(!r?.account_id||r.product!==preview.product||r.month!==preview.month||r.name!==preview.name
      ||r.currency_mode!==preview.currency_mode||r.currencies?.join()!==preview.currencies.join()
      ||!r.statement_summary||r.statement_summary.transaction_count!==s.transaction_count
      ||r.statement_summary.file_sha256!==s.file_sha256||r.statement_summary.format_id!==s.format_id
      ||r.statement_summary.mapping_sha256!==s.mapping_sha256
      ||JSON.stringify(currencyTotals(r))!==JSON.stringify(currencyTotals(preview)))throw bad()
  invalidateReads()
  return r
}
