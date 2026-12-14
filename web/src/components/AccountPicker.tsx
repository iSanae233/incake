












import { useI18n } from "../i18n"
import { useEffect, useMemo, useState } from 'react'

import type { CounterAccountDisplay } from '../api/types'
import { fieldInvalidProps } from './Field'
import {
  Combobox, ComboboxCollection, ComboboxContent, ComboboxEmpty, ComboboxGroup,
  ComboboxHighlight, ComboboxInput, ComboboxItem, ComboboxLabel, ComboboxList,
} from './ui/combobox'

interface AcctBucket { label: string; items: string[] }
export interface AccountPickerGroup {
  side: 'exp' | 'inc' | 'counter'
  cn_l1: string
  rows: { account: string; cn_l2: string; detail?: string }[]
}

export function groupCounterAccounts(candidates: ({ account: string; name: string; cn_l1?: string } & CounterAccountDisplay)[]): AccountPickerGroup[] {
  if (!candidates.length) return []
  return [{
    side: 'counter',
    cn_l1: '往来',
    rows: candidates.map(candidate => ({
      account: candidate.account,
      cn_l2: candidate.counter_label || candidate.name,
      detail: candidate.counter_label ? undefined : candidate.cn_l1,
    })),
  }]
}

export function AccountPicker({
  groups, value, onPick, onSearchChange, autoFocus, disabled, id, 'aria-invalid': invalid,
  placeholder, currentLabel,
}: {
  id?: string
  groups: AccountPickerGroup[]
  value: string
  onPick: (account: string) => void
  onSearchChange?: (query: string) => void
  autoFocus?: boolean
  


  disabled?: boolean
  placeholder?: string
  currentLabel?: string
  'aria-invalid'?: boolean
}) {
  const { t: uiText } = useI18n()
   
   
   
   
   
  const cn = useMemo(() => {
    const m = new Map<string, { cn_l1: string; cn_l2: string; detail?: string }>()
    for (const g of groups) {
      for (const r of g.rows) m.set(r.account, { cn_l1: g.cn_l1, cn_l2: r.cn_l2, detail: r.detail })
    }
    return m
  }, [groups])

  const buckets = useMemo<AcctBucket[]>(() => groups
    .filter((g) => g.rows.length > 0)
    .map((g) => ({
      label: g.cn_l1 + (g.side === 'inc' ? '（收入）' : ''),
      items: g.rows.map((r) => r.account),
    })), [groups])

  const label = (account: string) => cn.get(account)?.cn_l2 ??
    (account === value ? currentLabel : undefined) ?? '科目名称未提供'

   
   
  const [typed, setTyped] = useState('')
  const [open, setOpen] = useState(false)
  useEffect(() => { if (disabled) setOpen(false) }, [disabled])

  return (
    <Combobox
      items={buckets}
      value={value || null}
      disabled={disabled}
      open={!disabled && open}
      onOpenChange={setOpen}
      onValueChange={(v) => onPick(typeof v === 'string' ? v : '')}
      onInputValueChange={(query, details) => {
        setTyped(query)
        if (details.reason === 'input-change' || details.reason === 'clear-press') onSearchChange?.(query)
      }}
      itemToStringLabel={label}
      filter={(account: string, query: string) => {
        const kw = query.trim().toLowerCase()
        if (!kw) return true
        const c = cn.get(account)
        if (c && (c.cn_l2.toLowerCase().includes(kw)
          || c.cn_l1.toLowerCase().includes(kw) || c.detail?.toLowerCase().includes(kw))) return true
        return account.toLowerCase().includes(kw)
      }}
    >
      <ComboboxInput id={id} {...fieldInvalidProps(invalid)} className="w-full" autoFocus={autoFocus} disabled={disabled}
                     onKeyDownCapture={event => {
                       if (event.key === 'Enter' && !event.currentTarget.getAttribute('aria-activedescendant')) event.preventDefault()
                     }}
                     placeholder={placeholder ?? uiText('搜科目名', 'Search accounts')} />
      <ComboboxContent>
        <ComboboxEmpty>{uiText("没有匹配的科目", "No matching accounts")}</ComboboxEmpty>
        <ComboboxList>
          <ComboboxCollection>
            {(bucket: AcctBucket) => (
              <ComboboxGroup key={bucket.label} items={bucket.items}>
                <ComboboxLabel>{bucket.label}</ComboboxLabel>
                <ComboboxCollection>
                  {(account: string) => (
                    <ComboboxItem key={account} value={account} title={account}>
                      <span className="min-w-0 break-words">
                        <span data-account-label><ComboboxHighlight text={label(account)} query={typed} /></span>
                        {cn.get(account)?.detail && (
                          <span className="block text-min text-ink-3">{cn.get(account)?.detail}</span>
                        )}
                      </span>
                    </ComboboxItem>
                  )}
                </ComboboxCollection>
              </ComboboxGroup>
            )}
          </ComboboxCollection>
        </ComboboxList>
      </ComboboxContent>
    </Combobox>
  )
}
