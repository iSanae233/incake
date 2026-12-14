import { useI18n } from "../../i18n"
import type { CorrectionOperation, SourceEdit, SourceValues } from '../../api/correctionTypes'
import { Banner } from '../layout/Banner'
import { Amount } from '../Amount'
import { ManualTransactionFields } from '../ManualTransactionFields'
import { useEffect, useRef } from 'react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../ui/table'

 
export function SourceValueComparison({ source, after }: { source: SourceEdit; after: Partial<SourceValues> | null }) {
  const { t: uiText } = useI18n()
  const before = source.effective_values
  if (!before || !after) return null
  const name = (account: string | undefined) => source.options?.source_accounts.find(row => row.account === account)?.name ?? '账户名称未提供'
  return <Table density="reading" height="content" scrollLabel={uiText("当前与修改后", "Current and proposed")}>
    <TableHeader><TableRow><TableHead className="text-left">{uiText("项目", "Item")}</TableHead><TableHead className="text-left">{uiText("当前", "Current")}</TableHead><TableHead className="text-left">{uiText("修改后", "Proposed")}</TableHead></TableRow></TableHeader>
    <TableBody><TableRow><TableCell className="text-left">{uiText("日期", "Date")}</TableCell><TableCell className="text-left">{before.date}</TableCell><TableCell className="text-left">{after.date ?? '—'}</TableCell></TableRow>
      <TableRow><TableCell className="text-left">{uiText("金额", "Amount")}</TableCell><TableCell className="text-left tnum"><Amount raw={before.amount} ccy={before.currency} tone="none" align="none" /></TableCell><TableCell className="text-left tnum"><Amount raw={after.amount ?? null} ccy={after.currency} tone="none" align="none" /></TableCell></TableRow>
      <TableRow><TableCell className="text-left">{uiText("账户", "Accounts")}</TableCell><TableCell className="text-left whitespace-normal" title={before.account_id}>{name(before.account_id)}</TableCell><TableCell className="text-left whitespace-normal" title={after.account_id}>{after.account_id ? name(after.account_id) : '—'}</TableCell></TableRow>
    </TableBody>
  </Table>
}

export function SourceFactEditor({ source, value, onChange, disabled, error, canRead, onReadyChange }: {
  source: SourceEdit; value: Extract<CorrectionOperation, { type: 'source_correct' }>
  onChange: (value: CorrectionOperation) => void; disabled?: boolean; error?: { field?: string; detail: string }
  canRead?: () => boolean; onReadyChange?: (ready: boolean) => void
}) {
  const { t: uiText } = useI18n()
  const resetReady = value.reset === true && source.reset_available && Boolean(source.correction_revision) && source.correction_revision === value.correction_revision && source.version === value.version
  const notify = useRef(onReadyChange); notify.current = onReadyChange
  useEffect(() => { if (value.reset === true) notify.current?.(resetReady) }, [value.reset, resetReady])
  if (value.reset === true) return <div className="space-y-3" data-source-reset-editor>
    <SourceValueComparison source={source} after={source.original_values}/>
    {!resetReady && <Banner tone="warn">{source.reset_reason || uiText("这笔账单已变化，请重新读取后撤销修改。", "Statement changed. Reload it before undoing the change.")}</Banner>}
  </div>
  if (!source.available || !source.effective_values || !source.options) return <Banner tone="warn">{source.reason || uiText("这笔账单暂时不能修改。", "This transaction cannot be edited right now.")}</Banner>
  const initial = source.effective_values
  return <div className="space-y-3" data-source-fact-editor>
    <ManualTransactionFields value={{ ...initial, kind: source.options.kind, ...value.patch, sub_account: value.patch.sub_account ?? initial.sub_account ?? '', currency: value.patch.currency ?? initial.currency }}
      fields={source.editable_fields} disabled={disabled} failure={error} canRead={canRead} onReadyChange={onReadyChange}
      onChange={next => {
        const patch: Partial<SourceValues> = {}
        for (const key of source.editable_fields as (keyof SourceValues)[]) if (key in initial) {
          const text = next[key] ?? ''
          if (text !== (initial[key] ?? '')) patch[key] = text
        }
        onChange({ ...value, patch, summary: undefined, display_changes: undefined })
      }}/>
  </div>
}
