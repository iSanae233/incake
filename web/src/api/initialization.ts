import { ApiError } from './errors'
import { requestJson, requireReadContext, writeJson } from './transport'
import { invalidateReadPaths, readContext } from './readCache'
import type { Initialization, InitDraft, InitCommitted, InitPolicyOverview } from './initializationTypes'
const path = '/api/setup/initialization'
export type ReadyAccountInitialization = {
 mode: Initialization['mode']
 status: 'ready'
 required: false
 next_action: null
}

export function isReadyAccountInitialization(value: unknown): value is ReadyAccountInitialization {
 if (!value || typeof value !== 'object') return false
 const init = value as Partial<ReadyAccountInitialization>
 return (init.mode === 'own' || init.mode === 'demo' || init.mode === 'legacy') &&
  init.status === 'ready' && init.required === false && init.next_action === null
}

const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every(row => typeof row === 'string')
function draftShape(value: InitDraft | null | undefined): boolean {
 return Boolean(value && typeof value.ledger_name === 'string' && typeof value.start_month === 'string'
  && value.policy && typeof value.policy.capitalize_min === 'string'
  && ['capitalize', 'expense'].includes(value.policy.fixed_assets_treatment) && ['fair_value', 'cost'].includes(value.policy.crypto_measurement)
  && (value.managed_accounts === undefined || (Array.isArray(value.managed_accounts)
   && value.managed_accounts.every(a => a && ['deposit', 'credit_card'].includes(a.product)
    && [a.draft_id, a.name, a.currency, a.start_date].every(x => typeof x === 'string')
    && (a.statement_format == null || (typeof a.statement_format.provider === 'string'
     && Number.isSafeInteger(a.statement_format.revision) && a.statement_format.revision > 0
     && /^[0-9a-f]{64}$/.test(a.statement_format.mapping_sha256)))
    && (a.opened_on == null || typeof a.opened_on === 'string')
    && (a.opening_balance == null || typeof a.opening_balance === 'string'))))
  && Array.isArray(value.accounts) && value.accounts.every(row => row && typeof row.draft_id === 'string' && typeof row.channel === 'string' && typeof row.label === 'string'
   && row.params && typeof row.params === 'object' && !Array.isArray(row.params) && Object.values(row.params).every(value => typeof value === 'string')
   && (row.opened_on == null || typeof row.opened_on === 'string') && (row.funding_ref == null || typeof row.funding_ref === 'string'))
  && Array.isArray(value.opening_balances) && value.opening_balances.every(row => row && [row.draft_id, row.target_key, row.currency, row.amount].every(value => typeof value === 'string')))
}
function policyOverviewShape(value: InitPolicyOverview | undefined): boolean {
 if (value === undefined) return true
 return Boolean(value
  && Array.isArray(value.editable) && value.editable.every(row => row
   && typeof row.label === 'string'
   && ['fixed_assets_treatment', 'capitalize_min', 'crypto_measurement'].includes(row.field)
   && (row.field === 'capitalize_min' ? row.options === undefined : Array.isArray(row.options)
    && row.options.every(option => option && typeof option.value === 'string' && typeof option.label === 'string')))
  && Array.isArray(value.carried_settings) && value.carried_settings.every(row => row
   && typeof row.key === 'string' && typeof row.label === 'string' && typeof row.display_value === 'string')
  && Array.isArray(value.other_capitalize_min) && value.other_capitalize_min.every(row => row
   && typeof row.currency === 'string' && typeof row.amount === 'string'))
}

export const initializationState = (value: unknown): Initialization => {
 const init = value as Initialization | null
 if (!init || !['own', 'demo', 'legacy'].includes(init.mode) || !['not_started', 'draft', 'ready', 'recovery_required'].includes(init.status)
  || typeof init.required !== 'boolean' || typeof init.revision !== 'string' || !draftShape(init.defaults) || !(init.draft === null || draftShape(init.draft))
  || !policyOverviewShape(init.policy_overview)
  || !(init.starter_rules === undefined || Array.isArray(init.starter_rules) && init.starter_rules.every(group =>
    group && typeof group.category === 'string' && strings(group.names) && group.names.length > 0))
  || !Array.isArray(init.account_options) || !init.account_options.every(row => row && typeof row.draft_id === 'string' && typeof row.label === 'string' && typeof row.funding_required === 'boolean'
   && Array.isArray(row.funding_targets) && row.funding_targets.every(target => target && typeof target.ref === 'string' && typeof target.label === 'string' && ['draft', 'existing'].includes(target.scope) && typeof target.channel === 'string')
   && Array.isArray(row.balance_targets) && row.balance_targets.every(target => target && typeof target.key === 'string' && typeof target.label === 'string' && strings(target.currencies)))
  || (init.limits?.managed_products !== undefined && (!strings(init.limits.managed_products) || !init.limits.managed_products.every(p => ['deposit','credit_card'].includes(p))))
  || typeof init.limits?.accounts_editable !== 'boolean' || !strings(init.limits.currencies) || !init.limits.currencies.includes(init.limits.functional_currency) || !strings(init.limits.supported_policy_keys)
  || !strings(init.limits.policy_options?.fixed_assets_treatment) || !strings(init.limits.policy_options?.crypto_measurement)
  || typeof init.limits.amount_integer_digits !== 'number' || typeof init.limits.amount_fraction_digits !== 'number'
  || !Array.isArray(init.issues) || !init.issues.every(row => row && [row.field, row.code, row.detail].every(value => typeof value === 'string'))
  || !Array.isArray(init.allowed_actions) || !init.allowed_actions.every(action => ['save', 'confirm', 'recover'].includes(action))
  || !(init.execution === null || init.execution && typeof init.execution.id === 'string' && typeof init.execution.state === 'string')
  || !(init.next_action === null || init.next_action && ['resume_setup', 'month', 'settings', 'recover'].includes(init.next_action.kind))
  || init.required && (!init.next_action || !['resume_setup', 'recover'].includes(init.next_action.kind))
 ) throw new ApiError(502, '建账进度不完整，请刷新。')
 return init
}
const known = <T extends { initialization: Initialization }>(value: T): T => {
 initializationState(value?.initialization)
 return value
}
export const initialization = {
 save: async (revision: string, draft: InitDraft) => { const ticket = readContext(); const value = known(await requestJson<{ initialization: Initialization }>(path, { method: 'PUT', body: JSON.stringify({ revision, draft }) })); requireReadContext(ticket); invalidateReadPaths('/api/setup'); return value },
 confirm: async (revision: string, key: string) => known(await writeJson<InitCommitted>(path, { method: 'POST', body: JSON.stringify({ revision, idempotency_key: key, confirmed: true }) }, 'all')),
 recover: async (revision: string, executionId: string, key: string) => known(await writeJson<InitCommitted>(path + '/recover', { method: 'POST', body: JSON.stringify({ revision, execution_id: executionId, idempotency_key: key, confirmed: true }) }, 'all')),
}
