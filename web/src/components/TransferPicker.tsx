

















import { useI18n } from "../i18n"
import { useMemo, useState } from 'react'
import { fieldInvalidProps } from './Field'

import type { QueueDirection } from '../api/types'
import {
  Combobox, ComboboxCollection, ComboboxContent, ComboboxEmpty, ComboboxGroup,
  ComboboxHighlight, ComboboxInput, ComboboxItem, ComboboxLabel, ComboboxList,
} from './ui/combobox'

interface TransferPickerCandidate {
  account: string
  name: string
  currencies: string[]
  cn_l1?: string
}

interface Bucket { label: string; items: string[] }

export function TransferPicker({
  accounts, value, onPick, disabled, currency, direction, sourceAccount, id, 'aria-invalid': invalid,
}: {
  id?: string
  'aria-invalid'?: boolean
  accounts: TransferPickerCandidate[]
   
  value: string
   
  onPick: (account: string) => void
  disabled?: boolean
  

  currency?: string
   
  direction?: QueueDirection
   
  sourceAccount?: string | null
}) {
  const { t: uiText } = useI18n()
  const candidates = useMemo(() => accounts.filter((candidate) =>
    !sourceAccount || candidate.account !== sourceAccount), [accounts, sourceAccount])

  const byAccount = useMemo(() => {
    const m = new Map<string, TransferPickerCandidate>()
    for (const a of candidates) m.set(a.account, a)
    return m
  }, [candidates])

   
  const buckets = useMemo<Bucket[]>(() => {
    const out: Bucket[] = []
    for (const a of candidates) {
      const label = a.cn_l1 || '账户'
      const last = out[out.length - 1]
      if (last && last.label === label) last.items.push(a.account)
      else out.push({ label, items: [a.account] })
    }
    return out
  }, [candidates])

  const label = (account: string) => byAccount.get(account)?.name ?? account
  const picked = value ? byAccount.get(value) : undefined
   
  const crossCcy = Boolean(
    picked && currency && picked.currencies.length
      && !picked.currencies.includes(currency))

   
   
  const [typed, setTyped] = useState('')

  return (
    <div>
      <Combobox
        items={buckets}
        value={value || null}
        disabled={disabled}
        onValueChange={(v) => onPick(typeof v === 'string' ? v : '')}
        onInputValueChange={setTyped}
        itemToStringLabel={label}
        filter={(account: string, query: string) => {
          const kw = query.trim().toLowerCase()
          if (!kw) return true
          const a = byAccount.get(account)
          if (!a) return false
          return a.name.toLowerCase().includes(kw)
            || (a.cn_l1?.toLowerCase().includes(kw) ?? false)
            || a.account.toLowerCase().includes(kw)
        }}
      >
        <ComboboxInput id={id} {...fieldInvalidProps(invalid)} className="w-full" disabled={disabled}
                       placeholder={direction === 'in'
                         ? uiText("搜账户名（从哪个账户转来）", "Search source accounts")
                         : direction === 'out' || direction === undefined
                           ? uiText("搜账户名（转到哪个账户）", "Search destination accounts")
                           : uiText("搜账户名（选择对方账户）", "Search for the other account")} />
        <ComboboxContent>
          <ComboboxEmpty>{uiText("没有匹配的账户", "No matching accounts")}</ComboboxEmpty>
          <ComboboxList>
            <ComboboxCollection>
              {(bucket: Bucket) => (
                <ComboboxGroup key={bucket.label} items={bucket.items}>
                  <ComboboxLabel>{bucket.label}</ComboboxLabel>
                  <ComboboxCollection>
                    {(account: string) => (
                      <ComboboxItem key={account} value={account} title={account}>
                        <ComboboxHighlight text={label(account)} query={typed} />
                      </ComboboxItem>
                    )}
                  </ComboboxCollection>
                </ComboboxGroup>
              )}
            </ComboboxCollection>
          </ComboboxList>
        </ComboboxContent>
      </Combobox>

      {crossCcy && (
        <p className="mt-1 mb-0 text-tiny leading-notes text-warn">
          {uiText("币种不同，需自行处理汇兑损益。", "Different currencies. Record any exchange gain or loss separately.")}
        </p>
      )}
    </div>
  )
}
