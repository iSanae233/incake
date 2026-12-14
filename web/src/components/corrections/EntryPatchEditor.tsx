import { useI18n } from "../../i18n"
import { useEffect, useRef, useState } from 'react'
import { accountsApi } from '../../api/accounts'
import { ApiError } from '../../api/errors'
import type { AccountGroup, RegistryAccount, UpdateEntryInput, Vocab, EntryOption } from '../../api/types'
import { ENTRY_FIELD_CN } from '../../api/labels'
import { Field } from '../Field'
import { TransactionForm } from '../TransactionForm'
import { Input } from '../ui/input'
import { DateInput } from '../DateInput'
import { AccountSelect, AccountOptionPicker } from '../AccountSelect'
import { AccountPicker } from '../AccountPicker'
import { Banner } from '../layout/Banner'
import { RulePreview } from '../RulePreview'
import { Button } from '../ui/button'

type Patch = Omit<UpdateEntryInput, 'version'>
export function EntryPatchEditor({ fields, value, onChange, initial, disabled, fieldError, month, targetId, accountNames }: {
  fields: string[]; value: Patch; onChange: (next: Patch) => void; initial?: Record<string, unknown>
  disabled?: boolean; fieldError?: { field?: string; detail: string; options?: EntryOption[] }
  month?: string; targetId?: string | null; accountNames?: Record<string, string>
}) {
  const { t: uiText } = useI18n()
  const [picks, setPicks] = useState<{ groups: AccountGroup[]; accounts: RegistryAccount[]; vocab: Vocab } | null>(null)
  const [error, setError] = useState('')
  const needsPicks = fields.some(field => ['category', 'account_id', 'to_account_id', 'transfer_account_id'].includes(field))
  const noteOnly = fields.length === 1 && fields[0] === 'note'
  const noteInput = useRef<HTMLInputElement>(null), focusedNote = useRef(false)
  useEffect(() => {
    if (!needsPicks) return
    let active = true
    void Promise.all([accountsApi.accounts(), accountsApi.setup()]).then(([categories, setup]) => { if (active) setPicks({ groups: categories.groups, vocab: categories.vocab, accounts: setup.accounts }) })
      .catch((e: ApiError) => { if (active) setError(e.detail) })
    return () => { active = false }
  }, [needsPicks])
  useEffect(() => {
    if (noteOnly && !disabled && !focusedNote.current && noteInput.current) {
      noteInput.current.focus({ preventScroll: true }); focusedNote.current = true
    }
  }, [noteOnly, disabled])
  const set = (key: string, text: string) => onChange({ ...value, [key]: text })
  const category = value.category || (typeof initial?.category === 'string' ? initial.category : '')
  return <TransactionForm data-entry-patch-editor>
    {error && <Banner tone="bad">{error}</Banner>}
    {fields.map(field => {
      if (['sub_account', 'to_sub_account', 'transfer_sub_account', 'add_rule'].includes(field)) return null
      const text = String((value as Record<string, unknown>)[field] ?? '')
      const invalid = fieldError?.field?.split('.').at(-1) === field ? fieldError.detail : undefined
      const placeholder = initial?.[field] == null ? '未提供初值，留空不改' : String(initial[field])
      return <Field key={field} label={ENTRY_FIELD_CN[field] ?? field} hint={field === 'note' ? uiText("清空会移除原备注", "Clearing this will remove the original note") : undefined} error={invalid}>
        {field === 'category' ? <AccountPicker groups={picks?.groups ?? []} value={picks?.groups.some(group => group.rows.some(account => account.account === text)) ? text : ''} disabled={disabled || !picks} onPick={category => onChange({ ...value, category, transfer_account_id: '', transfer_sub_account: '' })}/>
          : ['account_id', 'to_account_id', 'transfer_account_id'].includes(field) ? <AccountSelect accounts={picks?.accounts ?? []} value={text} selectedName={accountNames?.[text]} placeholder={uiText("挑一个账户", "Choose an account")} disabled={disabled || !picks}
            onChange={id => onChange({ ...value, [field]: id, [field === 'transfer_account_id' ? 'transfer_sub_account' : field === 'to_account_id' ? 'to_sub_account' : 'sub_account']: '', ...(field === 'transfer_account_id' ? { category: '' } : {}) })}/>
          : field === 'date' ? <DateInput label={uiText("日期", "Date")} value={text} disabled={disabled} onChange={value => set(field, value)}/>
          : <Input ref={field === 'note' ? noteInput : undefined} inputMode={field === 'amount' ? 'decimal' : undefined} value={text} placeholder={placeholder} disabled={disabled} onChange={event => set(field, event.target.value)}/>}
        {invalid && fieldError?.options && <AccountOptionPicker options={fieldError.options} value={String((value as Record<string, unknown>)[field === 'transfer_account_id' ? 'transfer_sub_account' : field === 'to_account_id' ? 'to_sub_account' : field] ?? '')}
          disabled={disabled} onPick={account => set(field === 'transfer_account_id' ? 'transfer_sub_account' : field === 'to_account_id' ? 'to_sub_account' : field, account)}/>}
      </Field>
    })}
    {fields.includes('add_rule') && <div className="space-y-2">
      <span className="block text-min text-ink-3">{uiText("以后这样分类的关键词", "Keywords for future transactions")}</span>
      {(value.add_rule?.length ? value.add_rule : ['']).map((keyword, index) => <div key={index} className="flex gap-2">
        <Input disabled={disabled || Boolean(value.transfer_account_id) || !category} value={keyword} placeholder={uiText("关键词", "Keywords")} onChange={event => {
          const keywords = [...(value.add_rule?.length ? value.add_rule : [''])]; keywords[index] = event.target.value
          onChange({ ...value, add_rule: keywords.some(item => item !== '') ? keywords : [] })
        }}/>
        {Boolean(value.add_rule?.length) && <Button variant="outline" size="sm" disabled={disabled} aria-label={'移除第' + (index + 1) + '个关键词'} onClick={() => onChange({ ...value, add_rule: value.add_rule!.filter((_, i) => i !== index) })}>{uiText("移除", "Remove")}</Button>}
      </div>)}
      {Boolean(value.add_rule?.length) && <Button variant="outline" size="sm" disabled={disabled || Boolean(value.transfer_account_id) || !category} onClick={() => onChange({ ...value, add_rule: [...(value.add_rule ?? []), ''] })}>{uiText("添加关键词", "Add keyword")}</Button>}
      {month && category && value.add_rule?.some(keyword => keyword.trim()) && <RulePreview month={month} account={category} keywords={value.add_rule} excludeId={targetId ?? undefined}/>}
    </div>}
  </TransactionForm>
}
