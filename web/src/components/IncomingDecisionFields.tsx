import { useI18n } from "../i18n"
import { TransactionFormGrid, TransactionFormAction } from './TransactionForm'
import type { QueueNamedAccount } from '../api/types'
import { Field } from './Field'
import { Input } from './ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

 
export function IncomingDecisionFields({ kind, candidates, target, note, disabled, onChange, fieldError, onCreate }: {
  kind: 'refund' | 'borrowing'
  candidates: QueueNamedAccount[]
  target: string
  note: string
  disabled: boolean
  onChange: (target: string, note: string) => void
  fieldError: (field: string) => string | null
  onCreate?: () => void
}) {
  const { t: uiText } = useI18n()
  const selected = candidates.some((c) => c.account === target) ? target : ''
  const targetField = kind === 'refund' ? 'account' : 'liability_account'
  return <TransactionFormGrid data-incoming-fields={kind}>
    <Select items={candidates.map((c) => ({ value: c.account, label: c.name }))}
      value={selected || null} disabled={disabled}
      onValueChange={(v) => onChange(typeof v === 'string' ? v : '', note)}>
      <Field label={kind === 'refund' ? uiText("退回哪类支出", "Original expense category") : uiText("借入哪个欠款账户", "Liability account")}
        hint={kind === 'refund' ? uiText("请选择原费用类别", "Select original expense category") : uiText("请选择欠款账户", "Select a liability account")}
        error={fieldError(targetField) ?? undefined}
        action={kind === 'borrowing' && onCreate ? <TransactionFormAction type="button" disabled={disabled} onClick={onCreate} aria-label={uiText("新建借款账户", "New loan account")}>{uiText("＋ 新建", "+ New")}</TransactionFormAction> : null}>
        <SelectTrigger className="w-full"><SelectValue placeholder={uiText("请选择", "Select")} /></SelectTrigger>
      </Field>
      <SelectContent>{candidates.map((c) => <SelectItem key={c.account} value={c.account}>
        {c.cn_l1 && c.cn_l1 !== c.name ? `${c.name}（${c.cn_l1}）` : c.name}
      </SelectItem>)}</SelectContent>
    </Select>
    {candidates.length === 0 && <p className="col-span-full m-0 text-tiny text-ink-3">
      {kind === 'refund' ? uiText("没有可用的原费用类别，请核对账户设置。", "No eligible expense categories. Check account settings.") : uiText("没有可用的欠款账户，请核对账户设置。", "No eligible liability accounts. Check account settings.")}
    </p>}

    <Field label={kind === 'refund' ? uiText("退款说明", "Refund details") : uiText("用途说明", "Payment purpose")} hint={uiText("请填写说明，随本笔确认保存", "Add a note to save with this decision")}
      error={fieldError('note') ?? undefined}>
      <Input data-incoming-note value={note} disabled={disabled} onChange={(e) => onChange(target, e.target.value)} />
    </Field>
  </TransactionFormGrid>
}
