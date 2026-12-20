import { requestJson, writeJson } from './transport'
import { ApiError } from './errors'

export type ManagedSource = {
  currencies?: string[]
  can_switch_mode:boolean; statement_summary?:import('./sourceTypes').StatementSummary|null
  original?:{name:string;version?:string}|null; start_month?:string|null
  account_id:string; name:string; product:'deposit'|'credit_card'; currency:string
  provider:string|null; mode:'manual'|'automatic'; available:boolean; can_upload:boolean
  blocking:boolean; issue:string|null; revision:string
}
export type Activity = 'complete'|'no_activity'|'incomplete'
export type CheckRow = {
  account_id:string; currency:string; product:'deposit'|'credit_card'; name:string; rev:string
  start:string; end:string; transaction_count:number; opening_balance:string|null
  book_balance:string|null; actual_balance:string|null; difference:string|null; statement_balance:string|null
  status:'opening_missing'|'missing'|'incomplete'|'difference'|'stale'|'confirmed'|'verified'
  allowed_activities?:Activity[]; activity:Activity|null; can_confirm:boolean; required:boolean; issue?:{code:string;detail:string}
}
export type Report = { manual_csv_pending?:{month:string;detail:string}; month:string; accounts:CheckRow[]; complete:boolean; manual_only:boolean; blockers:{detail:string}[] }
const path = (month:string) => '/api/months/' + encodeURIComponent(month) + '/reconciliation'
const valid = (m:string,r:Report) => {
  if (r?.month !== m || !Array.isArray(r.accounts) || !Array.isArray(r.blockers)
    || r.accounts.some(a=>!a?.account_id || !a.rev || !a.currency || typeof a.can_confirm !== 'boolean'))
    throw new ApiError(502, '核对清单不完整，请刷新。')
  return r
}

export const reconciliation = {
  read: async (m:string) => valid(m, await requestJson<Report>(path(m))),
  confirm: async (m:string, row:CheckRow, activity:Activity, actual_balance:string) => {
    const {account_id,currency,rev} = row
    const next = valid(m,await writeJson<Report>(path(m),{method:'PUT',
      body:JSON.stringify({account_id,currency,rev,actual_balance,activity})},'all'))
    const matches=next.accounts.filter(a=>a.account_id === account_id && a.currency === currency)
    const normal = (s:string) => s.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '').replace(/^-0$/, '0')
    const saved=matches[0]
    if (matches.length !== 1 || !saved || saved.activity !== activity || typeof saved.actual_balance !== 'string'
      || normal(saved.actual_balance) !== normal(actual_balance))
      throw new ApiError(502, '保存结果未确认，请刷新核对。')
    return next
  },
  method: async (m:string, row:ManagedSource) => {
    const {account_id,currency,revision} = row
    const mode = row.mode === 'automatic' ? 'manual' : 'automatic'
    const next = await writeJson<ManagedSource>('/api/uploads/'+encodeURIComponent(m)+'/account-method',{
      method:'PUT',body:JSON.stringify({account_id,currency,mode,revision})},'all')
    if(next?.account_id !== account_id || next.currency !== currency || next.mode !== mode || !next.revision)
      throw new ApiError(502, '请刷新本月核对方式。')
    return next
  },
}
