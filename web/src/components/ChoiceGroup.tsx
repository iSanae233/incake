import { TRANSACTION_FOCUS, useTransactionForm } from './ui/transactionFormContext'
import { RadioGroup } from '@base-ui/react/radio-group'
import { Radio } from '@base-ui/react/radio'

 
export function ChoiceGroup({ label, value, options, onChange, size = 'compact', wrap = false, disabled = false }: {
  label: string; value: string | null
  options: { value: string; label: string }[]
  onChange: (value: string) => void
  size?: 'default' | 'compact'
  wrap?: boolean | 'twoColumns'
  disabled?: boolean
}) {
  const transaction = useTransactionForm()
  size = transaction ? 'compact' : size
  const groupLayout = wrap === 'twoColumns' ? 'grid min-w-0 grid-cols-2 gap-1.5 sm:flex sm:flex-wrap'
    : wrap ? 'flex min-w-0 flex-wrap gap-1.5'
      : size === 'default' ? 'flex w-full flex-wrap gap-1' : 'inline-flex h-8 w-fit max-w-full items-stretch gap-0.5 rounded-input border border-input bg-field p-0.5'
  return <RadioGroup aria-label={label} disabled={disabled} value={value} onValueChange={next => { if (next !== null) onChange(next) }}
    data-size={size} className={groupLayout}>
    {options.map(option => <Radio.Root key={option.value} value={option.value}
      data-choice-value={wrap ? option.value : undefined}
      data-size={size} className={(wrap ? 'min-h-8 max-w-full border border-input bg-field data-checked:border-forest ' : size === 'default' ? 'bg-bg-neutral ' : '') + "inline-flex items-center justify-center whitespace-nowrap rounded-input px-3 text-sm data-[size=default]:h-10 data-[size=default]:flex-auto data-[size=default]:text-body text-ink-2 cursor-pointer hover:bg-control-hover data-checked:bg-control-selected data-checked:text-control-selected-fg data-checked:font-bold focus-visible:outline-none data-disabled:pointer-events-none data-disabled:opacity-disabled " + (transaction ? TRANSACTION_FOCUS : "focus-visible:ring-3 focus-visible:ring-bright")}>
      <span data-label={option.label} className="inline-grid before:invisible before:col-start-1 before:row-start-1 before:font-bold before:content-[attr(data-label)]">
        <span className="col-start-1 row-start-1">{option.label}</span>
      </span>
    </Radio.Root>)}
  </RadioGroup>
}
