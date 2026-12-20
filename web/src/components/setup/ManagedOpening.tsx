import { Wallet } from 'lucide-react'
import { useState } from 'react'
import { useViewState } from '../../api/useRead'
import type { ManagedAccount, ManagedAccountOptions } from '../../api/accountRegistration'
import { useI18n } from '../../i18n'
import { enterSubmits } from '../../lib/form'
import { Field } from '../Field'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { useRegistration } from './ManagedAccountFields'

interface Props {
  account: ManagedAccount
  options: ManagedAccountOptions
  onSaved: () => void
}

export function ManagedOpening(props: Props) {
  const { account, options } = props
  if (!options.rev || account.closed_date || account.can_set_opening === false) return null
  if (account.currencies?.length && account.opening_balances) return <>
    {account.currencies.filter(unit=>account.opening_balances?.[unit]===null).map(unit=>
      <OpeningForm {...props} key={account.account_id+'/'+unit} account={{...account,currency:unit,opening_balance:null}}/>)}
  </>
  if (account.opening_balance !== null) return null
  return <OpeningForm {...props} key={account.account_id + '/' + account.currency}/>
}

function OpeningForm({ account, options, onSaved }: Props) {
  const { t } = useI18n()
  const key = JSON.stringify([account.account_id, account.currency, account.start_date])
  const [amount, setAmount] = useViewState('opening-amount:' + key, '')
  const [open, setOpen] = useState(false)
  const [done, setDone] = useState(false)
  const write = useRegistration(() => { setAmount(''); setDone(true); onSaved() }, 'opening-request:' + key)
  const blocked = write.busy || !amount.trim()
  const submit = () => {
    if (!blocked) void write.submit({ rev: options.rev, currency: account.currency,
      account_id: account.account_id, opening_balance: amount.trim() })
  }
  const card = account.product === 'credit_card'
  const label = card ? t('期初欠款', 'Opening amount owed') : t('期初余额', 'Opening balance')
  if (done) return <p role="status" className="m-0 text-sm">{t('已保存', 'Saved')}</p>
  if (!open) return <Button data-account-dirty={!!amount || undefined} type="button" size="sm" variant="outline" onClick={() => setOpen(true)}>
    <Wallet aria-hidden="true"/>{write.uncertain ? t('核实保存结果', 'Check save status') : card ? t('补期初欠款', 'Add opening debt') : t('补期初余额', 'Add opening balance')}
    {(account.currencies?.length??0)>1&&' '+account.currency}
  </Button>
  return <form data-account-dirty={!!amount || undefined} className="grid w-full max-w-sm gap-3" {...enterSubmits(submit, blocked)}>
    <Field label={[label, account.currency, account.start_date].join(' ')}
      error={write.error}>
      <Input autoComplete="off" inputMode="decimal" value={amount} disabled={write.busy || write.uncertain}
        onChange={event => { setAmount(event.target.value); write.clearError() }}/>
    </Field>
    <div className="flex flex-wrap gap-2">
      <Button type="submit" size="sm" loading={write.busy} disabled={blocked}>
        {write.uncertain ? t('重试', 'Retry') : t('保存', 'Save')}
      </Button>
      <Button type="button" size="sm" variant="link" disabled={write.busy} onClick={() => {
        setOpen(false)
        if (!write.uncertain) { setAmount(''); write.clearError() }
      }}>{write.uncertain ? t('收起', 'Collapse') : t('取消', 'Cancel')}</Button>
    </div>
  </form>
}
