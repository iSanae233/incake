import { useEffect, useRef, useState } from 'react'
import { monthApi, type StatementFields } from '../../api/months'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import type { StatementPreview, StatementSummary, StatementProduct } from '../../api/sourceTypes'
import type { UploadChannelRow, UploadOriginal, UploadResult } from '../../api/types'
import { useI18n } from '../../i18n'
import { StatementComparison } from '../StatementSummaryView'
import { Amount } from '../Amount'
import { Button } from '../ui/button'
import { bytes, when } from './uploadModel'

export type PreviewSelection = {
  sequence: number
  file: File
  original: UploadOriginal | null
  context: number
  request: Promise<StatementPreview>
  fields?: StatementFields
}

type Destination = Pick<UploadChannelRow, 'account_id' | 'name' | 'id' | 'format_id' | 'currency' | 'slot' | 'product' | 'identity_required' | 'mapping_revision'>
  & { mapping_sha256?: string }
const previewDetails = new Map([
  ['此格式遗漏了账号或币种列，请核对格式。', 'Check the mapping for a missing account or currency column.'],
  ['含多个本方标识，请先核实账号列。', 'Multiple account identifiers. Check the account columns first.'],
  ['这份账单没有所选月份的流水或账期。', 'No transactions or statement period for the selected month.'],
  ['新账单未包含本月已有记录，请合并导出后再上传。', 'Export both periods together to keep the existing records for this month.'],
  ['请选择账户和结算币种。', 'Select the account and settlement currency.'],
])
export type LocalFormat = { product: StatementProduct; identity_required: boolean; currency_required: boolean }
function localFormat(value: unknown): value is LocalFormat {
  const row = value as Partial<LocalFormat> | null
  return (row?.product === 'deposit' || row?.product === 'credit_card') &&
    typeof row.identity_required === 'boolean' && typeof row.currency_required === 'boolean'
}

function sameReceipt(summary: StatementSummary, saved?: StatementSummary | null) {
  return saved && summary.file_sha256 && summary.file_sha256 === saved.file_sha256 &&
    summary.mapping_sha256 === saved.mapping_sha256 && summary.mapping_revision === saved.mapping_revision &&
    summary.format_id === saved.format_id && summary.currency === saved.currency &&
    summary.binding_digest === saved.binding_digest &&
    (summary.outside_month_count ?? 0) === (saved.outside_month_count ?? 0) &&
    summary.schema_version === saved.schema_version && summary.reader_version === saved.reader_version
}

export function StatementPreviewPanel({ selection, month, channel, current, onCancel, onRetry, onSaved, onStale,
  onSaving, onCurrency, onFormat, disabled }: {
  selection: PreviewSelection
  month: string
  channel: Destination
  current: UploadOriginal | null
  onCancel: () => void
  onRetry: () => void
  onSaved: (result: UploadResult) => void
  onStale: () => void
  onSaving?: (saving: boolean) => void
  onCurrency?: (currency: string) => void
  onFormat?: (format: LocalFormat) => void
  disabled?: boolean
}) {
  const { t, locale } = useI18n()
  const { file, original, context, request, fields } = selection
  const [reply, setReply] = useState<StatementPreview | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const sending = useRef(false)
  const changed = current?.name !== original?.name || current?.version !== original?.version
  const mismatch = changed || Boolean(original && !original.version)
  const { account_id: owner, id, format_id: format, currency, mapping_revision: revision, product, mapping_sha256: mappingDigest } = channel
  const displayName = reply?.account_name && !channel.name.includes(reply.account_name) ? reply.account_name : channel.name
  const selectable = Boolean(reply?.preview_token && owner && (!fields || fields.currency) && reply.can_save !== false)
  const message = (failure: unknown, fallback: string) => {
    const detail = publicErrorMessage(failure, '')
    return detail && !(fields?.identity && detail.includes(fields.identity)) ? t(detail, fallback) : fallback
  }

  useEffect(() => {
    let live = true
    request.then(preview => {
      if (!live || context !== readContext()) return
      const summary = preview?.statement_summary
      if (!summary || !Array.isArray(summary.declared) || !Array.isArray(summary.gaps) || !summary.currency
        || !Number.isSafeInteger(summary.transaction_count) || summary.transaction_count < 0
        || (format && format !== summary.format_id) || (currency && currency !== summary.currency)
        || (revision && revision !== summary.mapping_revision) || (mappingDigest && mappingDigest !== summary.mapping_sha256)
        || (product && preview.product && product !== preview.product)
        || (preview.account_id && preview.account_id !== owner)
        || (fields && (typeof preview.can_save !== 'boolean' || !summary.format_id || !summary.mapping_revision
          || (preview.can_save && (!owner || !preview.account_id || !summary.file_sha256 || !summary.mapping_sha256))))
        || (preview.can_save !== false && (!preview.account_name || typeof preview.preview_token !== 'string' || !preview.preview_token.trim())))
        throw new Error('Unexpected preview')
      setReply(preview)
      if (fields?.mapping && localFormat(preview)) onFormat?.(preview)
      onCurrency?.(summary.currency)
    }).catch(failure => {
      if (!live || context !== readContext()) return
      if (fields?.mapping && failure instanceof ApiError && localFormat(failure.body)) onFormat?.(failure.body)
      setError(message(failure, t('无法预览，请核对文件、账户和月份。', 'Check the file, account and month before retrying.')))
    })
    return () => { live = false }
  }, [request, context, currency, format, revision, owner, product, mappingDigest, t])

  const confirm = async () => {
    if (sending.current || !selectable || !owner || !reply || error || mismatch || disabled || context !== readContext()) return
    sending.current = true; setBusy(true); onSaving?.(true)
    try {
      const result = await monthApi.putUpload(month, id, file, !!original, channel.slot ?? undefined,
        owner, original?.version, reply.preview_token, fields)
      if (result?.channel !== id || !result.name || !result.version || (result.account_id && result.account_id !== owner) ||
          (fields && !result.account_id) ||
          (reply.statement_summary.file_sha256 && !sameReceipt(reply.statement_summary, result.statement_summary)))
        throw new Error('Unexpected statement receipt')
      if (context === readContext()) onSaved(result)
    } catch (failure) {
      if (context !== readContext()) return
      const uncertain = !(failure instanceof ApiError) || failure.status === 0 || failure.status >= 500
      if (uncertain && reply.statement_summary.file_sha256) {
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
      setError(uncertain
        ? t('上传结果未确认，请核对后重新预览。', 'Upload not confirmed. Check the statement and preview again.')
        : message(failure, t('原件或关联已变化，请重新预览。', 'The original or binding changed. Preview again.')))
      onStale()
    } finally {
      sending.current = false
      setBusy(false)
      onSaving?.(false)
    }
  }

  return <div data-statement-preview aria-live="polite" className="min-w-0 max-w-2xl space-y-2 rounded-input bg-bg-neutral p-3 text-sm [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-baseline gap-x-2">
      <strong>{t('上传预览', 'Statement preview')}</strong>
      <span>{month}</span>
      {owner && <span>{displayName}</span>}
    </div>
    <div className="flex flex-wrap gap-x-2 text-min text-ink-3"><bdi>{file.name}</bdi><span>{bytes(file.size, locale)}</span></div>
    {mismatch || error
      ? <p className="m-0 text-neg" role="alert">{error || t('原件已变化，请重新预览。', 'The original changed. Preview again.')}</p>
      : reply ? <>
        <StatementComparison previous={reply.previous_statement_summary} current={{
          ...reply.statement_summary, product: reply.product ?? product ?? reply.statement_summary.product
        }} />
        {!!reply.preview_rows?.length && <div data-statement-rows className="grid min-w-0 grid-cols-[auto_auto_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 text-min">
          <span>{t('原行', 'Row')}</span><span>{t('记账日', 'Posting date')}</span>
          <span className="text-right">{t('账户变动', 'Account change')}</span>
          {reply.preview_rows.map(row => <div key={row.row} className="contents">
            <span>{row.row}</span><time>{row.booking_date}</time>
            <Amount raw={row.account_delta} ccy={reply.statement_summary.currency} size="sm" overflow="scroll" />
          </div>)}
        </div>}
        {!selectable ? <p role="status" className="m-0 text-min text-warn">
          {reply.detail && !(fields?.identity && reply.detail.includes(fields.identity))
            ? t(reply.detail, previewDetails.get(reply.detail) ?? reply.detail)
            : t('仅供预览，请核对账户、币种和月份。', 'Preview only. Check the account, currency and month.')}
        </p> : <>
          {(reply.identity_required ?? channel.identity_required) === false &&
            <p className="m-0 text-min">{t('原件未列账号，本次记入所选账户。', 'No account number in this file. This upload uses the selected account.')}</p>}
          {original && <div className="flex flex-wrap gap-x-2 text-min text-warn">
            <span>{t('将替换原件', 'Replaces')}</span><bdi>{original.name}</bdi><time>{when(original.mtime, locale)}</time>
          </div>}
        </>}
      </> : <p className="m-0 text-ink-3" role="status">{t('正在预览…', 'Reading statement…')}</p>}
    <div className="flex flex-wrap gap-2">
      {error || mismatch
        ? <Button type="button" size="sm" disabled={busy || disabled} onClick={onRetry}>{t('重新预览', 'Preview again')}</Button>
        : selectable && <Button type="button" size="sm" loading={busy} disabled={busy || disabled} onClick={confirm}>
          {original ? t('确认替换', 'Confirm replacement') : t('确认上传', 'Confirm upload')}
        </Button>}
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onCancel}>{t('取消', 'Cancel')}</Button>
    </div>
  </div>
}
