import type { CreateEntryInput, Vocab, EntryOption } from '../api/types'
import { ManualTransactionFields } from './ManualTransactionFields'

 
export function ManualEntryFields({ value, picks, onChange, onCreated, disabled, failure, onReadyChange }: {
  value: CreateEntryInput
  picks: { vocab: Vocab | null } | null
  onChange: (value: CreateEntryInput) => void; onCreated: () => void; disabled?: boolean
  failure?: { field?: string; detail: string; options?: EntryOption[] } | null
  accountNames?: Record<string, string>; onReadyChange?: (ready: boolean) => void
}) {
  return <ManualTransactionFields noteLabel="摘要" value={value} onChange={onChange} vocab={picks?.vocab} onCreated={onCreated} disabled={disabled} failure={failure ?? undefined} onReadyChange={onReadyChange}/>
}
