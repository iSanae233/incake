import { ApiError } from './errors'
import { acceptRead, cachedRead, expireRead, invalidateReadPaths, readContext } from './readCache'
import { postForm, requestJson, requireReadContext } from './transport'
import type { ManagedProduct } from './accountRegistration'

export type StatementFormat = {
  format_id: string
  provider: string
  institution_id: string
  region: string
  name: string
  name_en: string
  aliases: string[]
  product: ManagedProduct
  export_name: string
  export_name_en: string
  revision: number
  mapping_sha256: string
  installed_revision: number | null
  installed_mapping_sha256?: string | null
  installed_withdrawn?: boolean
  installed_format?: Omit<StatementFormat, 'provider' | 'can_remove' | 'installed_revision' | 'installed_format'> | null
  compatible: boolean
  withdrawn: boolean
  changes: string
  guide: string
  identity_required?: boolean
  can_remove: boolean
}
export type FormatBinding = {
  confirmed_format?: string
  provider: string
  format_id: string
  mapping_sha256?: string
  withdrawn?: boolean
  mapping_revision: number
  start_month: string
  currency: string
  revision: string
  stop_month?: string | null
}
export type FormatTarget = {
  account_id: string
  name: string
  product: ManagedProduct
  currencies: string[]
  start_month: string
  stop_month?: string | null
  binding: FormatBinding | null
  pending_format?: Pick<StatementFormat, 'provider' | 'revision' | 'mapping_sha256'> | null
  can_link: boolean
  reason?: string
}
export type FormatDirectory = {
  status: 'ready' | 'offline' | 'unconfigured' | 'empty' | 'unavailable' | 'expired'
  revision: string
  formats: StatementFormat[]
  accounts: FormatTarget[]
}
export type FormatPreview = {
  preview_token: string
  account_id: string
  currency: string
  start_month: string
  identity_hint: string | null
  record_count: number
  inflow: string
  outflow: string
  preview_rows: { booking_date: string; account_delta: string }[]
}
export type FormatSelection = {
  account: FormatTarget
  format: StatementFormat
  month: string
  currency: string
  file: File
}
export const directoryPath = '/api/statement-formats'
const product = (value: string) => value === 'deposit' || value === 'credit_card'
const strings = (items: unknown): items is string[] => Array.isArray(items) && items.every(i => typeof i === 'string')
const revision = (value: number) => Number.isSafeInteger(value) && value > 0
const amount = (value: string) => typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value)
const invalid = () => new ApiError(502, '账单格式不完整，请刷新。')

export const formatKey = (format: StatementFormat) => JSON.stringify([format.format_id, format.revision, format.mapping_sha256])
export const installed = (format: StatementFormat) => format.installed_revision === format.revision
  && (!format.installed_mapping_sha256 || format.installed_mapping_sha256 === format.mapping_sha256)
export const available = (format: StatementFormat) => format.compatible && !format.withdrawn

function directory(data: FormatDirectory) {
  if (!data || !['ready', 'offline', 'unconfigured', 'empty', 'unavailable', 'expired'].includes(data.status)
    || typeof data.revision !== 'string' || !Array.isArray(data.formats) || !Array.isArray(data.accounts)
    || data.formats.some(f => !f || !f.format_id || !f.provider || !f.name || !f.export_name || !product(f.product)
      || !revision(f.revision) || !f.mapping_sha256 || !strings(f.aliases)
      || typeof f.compatible !== 'boolean' || typeof f.withdrawn !== 'boolean'
      || (f.installed_revision != null && !revision(f.installed_revision)))
    || new Set(data.formats.map(formatKey)).size !== data.formats.length
    || data.accounts.some(a => !a || !a.account_id || !a.name || !product(a.product) || !strings(a.currencies)
      || typeof a.can_link !== 'boolean' || (a.binding && (!a.binding.revision || !a.binding.format_id || !a.binding.currency)))
    || new Set(data.accounts.map(a => a.account_id)).size !== data.accounts.length) throw invalid()
  return data
}

function refreshBindings() {
  for (const path of ['/api/setup', '/api/booking', '/api/months', '/api/uploads']) invalidateReadPaths(path)
}

async function change(action: 'refresh' | 'install' | 'remove', selected?: StatementFormat) {
  const reference = action === 'remove' && selected?.installed_revision && selected.installed_mapping_sha256
    ? { format_id: selected.format_id, revision: selected.installed_revision, mapping_sha256: selected.installed_mapping_sha256 }
    : selected ? { format_id: selected.format_id, revision: selected.revision, mapping_sha256: selected.mapping_sha256 } : {}
  const data = directory(await requestJson<FormatDirectory>(directoryPath + '/' + action,
    { method: 'POST', body: JSON.stringify(reference) }))
  if (selected) {
    const row = data.formats.find(f => f.format_id === selected.format_id)
    if (action === 'install' ? !row || !installed(row) || formatKey(row) !== formatKey(selected) : row?.installed_revision != null) throw invalid()
  }
  acceptRead(directoryPath, data)
  refreshBindings()
  return data
}

function formFor({ account, currency, month, format, file }: FormatSelection) {
  const form = new FormData()
  form.set('file', file)
  form.set('account_id', account.account_id)
  form.set('format_id', format.format_id)
  form.set('revision', String(format.revision))
  form.set('mapping_sha256', format.mapping_sha256)
  form.set('start_month', month)
  form.set('currency', currency)
  form.set('action', account.binding ? 'update' : 'link')
  if (account.binding) form.set('expected_binding', account.binding.revision)
  return form
}

function sameTarget(p: FormatPreview, selection: FormatSelection) {
  return p?.account_id === selection.account.account_id && p.currency === selection.currency && p.start_month === selection.month
}

async function preview(selection: FormatSelection) {
  const result = await postForm<FormatPreview>(directoryPath + '/preview', formFor(selection), () => undefined)
  if (!sameTarget(result, selection) || typeof result.preview_token !== 'string' || !result.preview_token.trim()
      || !Number.isSafeInteger(result.record_count) || result.record_count < 0 || !amount(result.inflow) || !amount(result.outflow)
      || (result.identity_hint != null && (typeof result.identity_hint !== 'string' || !/^(?:\*{4}|••••).{0,4}$/u.test(result.identity_hint)))
      || !Array.isArray(result.preview_rows) || result.preview_rows.some(r =>
        !r || !/^\d{4}-\d{2}-\d{2}$/.test(r.booking_date) || !amount(r.account_delta))) throw invalid()
  return result
}

async function confirm(selection: FormatSelection, result: FormatPreview) {
  if (!sameTarget(result, selection) || !result.preview_token) throw invalid()
  const form = formFor(selection)
  form.set('preview_token', result.preview_token)
  const reply = await postForm<{ account_id: string; upload_href: string | null }>(directoryPath + '/confirm', form, () => undefined)
  if (reply?.account_id !== selection.account.account_id) throw invalid()
  refreshBindings()
  return reply
}

async function stop(account: FormatTarget, start_month: string) {
  if (!account.binding) throw invalid()
  const reply = await requestJson<{ stopped: boolean }>(directoryPath + '/stop', {
    method: 'POST', body: JSON.stringify({ account_id: account.account_id, start_month, expected_binding: account.binding.revision }),
  })
  if (reply?.stopped !== true) throw invalid()
  refreshBindings()
}

function read() {
  expireRead(directoryPath)
  return cachedRead(directoryPath, loadDirectory)
}

async function loadDirectory() {
  return directory(await requestJson<FormatDirectory>(directoryPath))
}

async function verify() {
  const scope = readContext()
  const data = await loadDirectory()
  requireReadContext(scope)
  acceptRead(directoryPath, data)
  refreshBindings()
  return data
}

async function importDirectory(file: File) {
  const form = new FormData()
  form.set('file', file)
  const data = directory(await postForm<FormatDirectory>(directoryPath + '/import', form, () => undefined))
  acceptRead(directoryPath, data)
  refreshBindings()
  return data
}

export const statementFormats = { read, change, preview, confirm, stop, verify, importDirectory }
