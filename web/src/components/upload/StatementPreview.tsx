import { useEffect, useRef, useState } from 'react'
import { monthApi } from '../../api/months'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import type { StatementPreview, StatementSummary } from '../../api/sourceTypes'
import type { UploadChannelRow, UploadOriginal, UploadResult } from '../../api/types'
import { useI18n } from '../../i18n'
import { StatementComparison } from '../StatementSummaryView'
import { FirstRows } from '../setup/FirstStatementRows'
import { Amount } from '../Amount'
import { Button } from '../ui/button'
import { when } from './uploadModel'

export type PreviewSelection = {
  sequence: number
  file: File
  original: UploadOriginal | null
  context: number
  request: Promise<StatementPreview>
}

const previewDetails = new Map([
  ['此格式遗漏了账号或币种列，请核对格式。', 'Check the mapping for a missing account or currency column.'],
  ['含多个本方标识，请先核实账号列。', 'Multiple account identifiers. Check the account columns first.'],
  ['这份账单没有所选月份的流水或账期。', 'No transactions or statement period for the selected month.'],
  ['新账单未包含本月已有记录，请合并导出后再上传。', 'Export both periods together to keep the existing records for this month.'],
  ['结单期间与所选月份不符。', 'Statement period does not match this month.'],
  ['这份 PDF 已加密，请在本机解密后重新选择。', 'Decrypt the PDF locally before selecting it again.'],
  ['本月已接收过这份账单。', 'This statement has already been received for this month.'],
  ['结单本户尾号与账户资料不一致，请核对。', 'The account number does not match this account.'],
  ['N26 结单的本户 IBAN 与已确认账户不符。', 'The IBAN does not match this account.'],
])

export function sameReceipt(summary: StatementSummary, saved?: StatementSummary | null) {
  return saved && summary.file_sha256 && summary.file_sha256 === saved.file_sha256 &&
    summary.mapping_sha256 === saved.mapping_sha256 && summary.mapping_revision === saved.mapping_revision &&
    summary.format_id === saved.format_id && summary.currency === saved.currency &&
    summary.binding_digest === saved.binding_digest &&
    (summary.outside_month_count ?? 0) === (saved.outside_month_count ?? 0) &&
    summary.schema_version === saved.schema_version && summary.reader_version === saved.reader_version &&
    JSON.stringify(summary.currency_totals) === JSON.stringify(saved.currency_totals)
}

const decimal = (v: unknown) => typeof v === 'string' && /^-?\d+(?:\.\d+)?$/.test(v)
function validEntries(reply: StatementPreview, channel: UploadChannelRow, month: string) {
  const { entries, currency_mode: mode, currencies, statement_summary: summary } = reply
  const units = channel.currencies?.length ? channel.currencies : channel.currency ? [channel.currency] : []
  if (!entries && !mode && !currencies)
    return !!summary.currency && (!units.length || units.includes(summary.currency))
  if (!Array.isArray(entries) || entries.length !== summary.transaction_count ||
      !Array.isArray(currencies) || !currencies.length || new Set(currencies).size !== currencies.length ||
      currencies.some(code => !/^[A-Z]{3}$/.test(code) || (units.length && !units.includes(code))) ||
      mode !== (currencies.length > 1 ? 'multi' : 'single')) return false
  const counts = new Map<string, number>()
  for (const entry of entries) {
    if (!currencies.includes(entry.currency) || !decimal(entry.account_delta) ||
        !/^\d{4}-\d\d-\d\d$/.test(entry.booking_date) ||
        (channel.community_csv && !entry.booking_date.startsWith(month + '-')) ||
        (entry.description != null && typeof entry.description !== 'string')) return false
    counts.set(entry.currency, (counts.get(entry.currency) ?? 0) + 1)
  }
  if (mode === 'single') return summary.currency === currencies[0] && !summary.currency_totals
  const totals = summary.currency_totals
  return summary.currency === null && Array.isArray(totals) && totals.length === currencies.length &&
    new Set(totals.map(r => r.currency)).size === currencies.length &&
    totals.every(r => currencies.includes(r.currency) && (counts.get(r.currency) ?? 0) === r.transaction_count &&
      decimal(r.inflow) && decimal(r.outflow) && (r.closing == null || decimal(r.closing)))
}

export function StatementPreviewPanel({ selection, month, channel, current, onCancel, onRetry, onSaved, onStale,
  onSaving, disabled }: {
  selection: PreviewSelection
  month: string
  channel: UploadChannelRow
  current: UploadOriginal | null
  onCancel: () => void
  onRetry: () => void
  onSaved: (result?: UploadResult) => void
  onStale: () => void
  onSaving: (saving: boolean) => void
  disabled: boolean
}) {
  const { t, locale } = useI18n()
  const { file, original, context, request } = selection
  const [reply, setReply] = useState<StatementPreview | null>(null)
  const [error, setError] = useState('')
  const [needsNewFile, setNeedsNewFile] = useState(false)
  const [busy, setBusy] = useState(false)
  const sending = useRef(false)
  const { account_id: owner, id, registration_channel: registered } = channel
  const mismatch = current?.name !== original?.name || current?.version !== original?.version ||
    Boolean(original && !original.version) || Boolean(registered && reply && reply.replace_version !== original?.version)
  const duplicate = original && reply && sameReceipt(reply.statement_summary, reply.previous_statement_summary)
  const selectable = !!(reply?.preview_token && owner && reply.can_save !== false && !duplicate)
  const message = (failure: unknown, fallback: string) => {
    const detail = publicErrorMessage(failure, '')
    return detail ? t(detail, previewDetails.get(detail) ?? fallback) : fallback
  }

  useEffect(() => {
    let live = true
    request.then(preview => {
      if (!live || context !== readContext()) return
      const summary = preview?.statement_summary
      if (!summary || !Array.isArray(summary.declared) || !Array.isArray(summary.gaps)
        || !Number.isSafeInteger(summary.transaction_count) || summary.transaction_count < 0
        || !validEntries(preview, channel, month)
        || (channel.format_id && channel.format_id !== summary.format_id)
        || (channel.mapping_revision && channel.mapping_revision !== summary.mapping_revision)
        || (channel.product && preview.product && channel.product !== preview.product)
        || (preview.account_id != null && preview.account_id !== owner)
        || (preview.entries && !registered && preview.account_id !== owner)
        || (preview.can_save !== false && (!preview.account_name || typeof preview.preview_token !== 'string' || !preview.preview_token.trim())))
        throw new Error('Unexpected preview')
      setReply(preview)
    }).catch(failure => {
      if (!live || context !== readContext()) return
      if (registered && failure instanceof ApiError) {
        const field = (failure.body as {field?: string} | null)?.field
        setNeedsNewFile(field === 'month' || failure.detail === '本月已接收过这份账单。')
      }
      setError(message(failure, t('预览失败，请核对文件、账户和月份。', 'Check the file, account and month.')))
    })
    return () => { live = false }
  }, [request, context, month, channel, t])

  const confirm = async () => {
    if (sending.current || !selectable || !owner || !reply || error || mismatch || disabled || context !== readContext()) return
    sending.current = true; setBusy(true); onSaving(true)
    try {
      if (registered) {
        await monthApi.confirmRegistered({month, channel: id, accountId: owner, file}, reply)
        if (context === readContext()) onSaved()
        return
      }
      const result = await monthApi.putUpload(month, id, file, !!original, channel.slot ?? undefined,
        owner, original?.version, reply.preview_token)
      if (result?.channel !== id || !result.name || !result.version || (result.account_id && result.account_id !== owner) ||
          (reply.entries && result.account_id !== owner) ||
          (reply.statement_summary.file_sha256 && !sameReceipt(reply.statement_summary, result.statement_summary)))
        throw new Error('Unexpected statement receipt')
      if (context === readContext()) onSaved(result)
    } catch (failure) {
      if (context !== readContext()) return
      const uncertain = !(failure instanceof ApiError) || failure.status === 0 || failure.status >= 500
      if (uncertain && !registered && reply.statement_summary.file_sha256) {
        const latest = await monthApi.uploads(month).catch(() => null)
        if (context !== readContext()) return
        const matches = latest?.month === month ? latest.channels.filter(row => row.community_csv && row.id === id
          && row.account_id === owner && row.file && sameReceipt(reply.statement_summary, row.statement_summary)) : []
        if (matches.length === 1 && matches[0]?.file) {
          onSaved({ ...matches[0].file, channel: id, replaced: !!original })
          return
        }
      }
      setReply(null)
      setError(uncertain ? t('请先核实上传结果。', 'Check the upload status first.')
        : message(failure, t('原件或关联已变更。', 'File or link changed.')))
      onStale()
    } finally {
      sending.current = false
      setBusy(false)
      onSaving(false)
    }
  }

  return <div data-statement-preview aria-live="polite" className="min-w-0 max-w-2xl space-y-3 text-sm wrap-anywhere">
    <div className="flex flex-wrap items-baseline gap-x-3">
      <strong><bdi>{file.name}</bdi></strong>
      <time>{month}</time>
      {registered && reply?.identity_hint && <span>{reply.identity_hint}</span>}
    </div>
    {mismatch || error
      ? <p className="m-0 text-neg" role="alert">{error || t('原件已变化，请刷新后重新核对。', 'The original changed. Refresh and review again.')}</p>
      : duplicate ? <p role="status" className="m-0">{t('本月已接收过这份账单。','This statement has already been received for this month.')}</p>
      : reply ? <>
        {reply.entries?.length && reply.currencies && reply.currency_mode ?
          <FirstRows result={{entries:reply.entries, currencies:reply.currencies, currency_mode:reply.currency_mode}}/> : null}
        <StatementComparison previous={reply.previous_statement_summary} current={{
          ...reply.statement_summary, product: reply.product ?? channel.product ?? reply.statement_summary.product
        }} />
        {!reply.entries && !!reply.preview_rows?.length && reply.statement_summary.currency && <div data-statement-rows className="grid min-w-0 grid-cols-[auto_auto_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 text-min">
          <span>{t('原行', 'Row')}</span><span>{t('记账日', 'Posting date')}</span>
          <span className="text-right">{t('账户变动', 'Account change')}</span>
          {reply.preview_rows.map(row => <div key={row.row} className="contents">
            <span>{row.row}</span><time>{row.booking_date}</time>
            <Amount raw={row.account_delta} ccy={reply.statement_summary.currency ?? undefined} size="sm" overflow="scroll" />
          </div>)}
        </div>}
        {!selectable ? <p role="status" className="m-0 text-min text-warn">
          {reply.detail ? t(reply.detail, previewDetails.get(reply.detail) ?? 'Check the account, currency and month.')
            : t('核对账户、币种和月份。', 'Check account, currency and month.')}
        </p> : <>
          {(reply.identity_required ?? channel.identity_required) === false &&
            <p className="m-0 text-min">{t('账单无账号，请核对所选账户。', 'No account number in this file. Check the account.')}</p>}
          {original && <div className="flex flex-wrap gap-x-2 text-min text-warn">
            <span>{t('将替换原件', 'Replaces')}</span><bdi>{original.name}</bdi><time>{when(original.mtime, locale)}</time>
          </div>}
        </>}
      </> : <p className="m-0 text-ink-3" role="status">{t('正在预览…', 'Reading statement…')}</p>}
    <div className="flex flex-wrap items-center gap-2">
      {selectable && !error && !mismatch && <strong className="wrap-anywhere">{channel.name}</strong>}
      {error || mismatch
        ? !needsNewFile && <Button type="button" size="sm" disabled={busy || disabled} onClick={onRetry}>{t('重新预览', 'Preview again')}</Button>
        : selectable && <Button type="button" size="sm" loading={busy} disabled={busy || disabled} onClick={confirm}
            variant={original ? 'danger' : 'default'}>
          {original ? t('确认替换', 'Confirm replacement') : t('确认导入', 'Confirm import')}
        </Button>}
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onCancel}>{t('取消', 'Cancel')}</Button>
    </div>
  </div>
}
