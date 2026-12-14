import { useRef, useState, useSyncExternalStore } from 'react'
import { useI18n } from '../i18n'
import { readContext, subscribeReads } from '../api/readCache'
import { publicErrorMessage } from '../api/errors'
import { reconciliation, type CheckRow, type Activity, type Report } from '../api/reconciliation'
import { BASE, navigate } from '../router'
import { Section, SectionHead, SectionBody } from './layout/Section'
import { Amount } from './Amount'
import { Field } from './Field'
import { Input } from './ui/input'
import { Button } from './ui/button'
import { FilterSelect } from './layout/FilterSelect'
import { ManualCsv } from './ManualCsv'

type Props = { month:string; disabled:boolean; onChanged:()=>unknown }

const reviewMessages = new Map([
  ['请先核实并采用已上传的账单。', 'Review and apply the uploaded statement first.'],
  ['请先采用账单，或选择本月手动核对。', 'Apply the statement or check this month manually.'],
  ['账单期初余额与账面不符，请先核对。', 'The opening balance differs from your books. Check it first.'],
  ['账单期末余额与账面不符，请核对流水。', 'The closing balance differs from your books. Check the transactions.'],
  ['账单与已入账流水不一致，请逐笔核对。', 'Check each transaction against the statement. The posted entries differ.'],
  ['实际余额与账面不符，请核对流水。', 'The actual balance differs from your books. Check the transactions.'],
  ['本期流水尚未核对完整。', 'Finish checking the transactions for this period.'],
  ['本期记录有变化，请重新核对。', 'Entries changed. Check this period again.'],
  ['请核对本期实际余额和流水。', 'Check the actual balance and transactions for this period.'],
  ['账单来源暂不可用。', 'The statement source is unavailable.'],
  ['此格式暂不可用，已核实的原件仍保留。', 'This format is unavailable. The verified original is still saved.'],
  ['无法核实已收原件，请恢复原件后核对。', 'The file could not be verified. Restore the original and check again.'],
  ['账单与当前账户或币种不一致，请核对关联。', 'The account or currency differs from the statement. Check the link.'],
])

export function AccountReconciliation({report, ...props}: Props & {report:Report}) {
  const {t}=useI18n()
  const ledger = useSyncExternalStore(subscribeReads,readContext)
  if (report.month !== props.month || (!report.accounts.length && !report.manual_csv_pending)) return null
  const [heading, done] = [t('期末核对','Month-end review'),t('已全部核对','All checked')]
  return <Section id="account-checks">
    <SectionHead title={heading} meta={report.complete ? done : props.month}/>
    <SectionBody>
      <div className="grid gap-7">
        {report.manual_csv_pending && <div className="flex flex-wrap items-center gap-3">
          <span role="status" className="text-sm text-warn">{t(report.manual_csv_pending.detail,
            `Reopen the original CSV to finish the ${report.manual_csv_pending.month} batch.`)}</span>
          <ManualCsv month={report.manual_csv_pending.month} disabled={props.disabled} onSaved={props.onChanged}/>
        </div>}
        {report.accounts.map(row => <AccountCheck key={JSON.stringify([ledger,props.month,row.account_id,row.currency,row.rev])}
          row={row} duplicate={report.accounts.some(other => other.account_id !== row.account_id && other.name === row.name)} {...props} />)}
      </div>
    </SectionBody>
  </Section>
}

function AccountCheck({row,month,disabled,onChanged,duplicate}: Props & {row:CheckRow; duplicate:boolean}) {
  const {t}=useI18n()
  const [amount,setAmount]=useState(row.actual_balance ?? '')
  const [activity,setActivity]=useState<Activity|''>(row.status === 'stale' ? '' : row.activity ?? '')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [edit,setEdit]=useState(false)
  const writing=useRef(false)
  const [scope]=useState(readContext)
  const settled=row.status === 'confirmed' || row.status === 'verified'
  const locked=busy || disabled
  const card=row.product==='credit_card'
  const label=card?t('实际欠款','Actual amount owed'):t('实际余额','Actual balance')
  const save=async()=>{
    if (!activity || !amount.trim() || locked || writing.current || !row.can_confirm || scope!==readContext()) return
    writing.current=true
    setBusy(true);setError('')
    try {
      await reconciliation.confirm(month,row,activity,amount.trim())
      if (scope!==readContext()) return
      await onChanged()
      setEdit(false)
    } catch (e) {
      if (scope===readContext()) setError(publicErrorMessage(e,t('请重新核对此账户。','Review this account again.')))
    } finally { writing.current=false; setBusy(false) }
  }
  const viewAccount=()=>navigate(BASE+'/setup?account='+encodeURIComponent(row.account_id))
  const name = duplicate ? row.name + ' ' + row.account_id : row.name
  return <div className="grid min-w-0 gap-3" role="group" aria-label={name+' '+row.currency}>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <span className="min-w-0 wrap-anywhere font-bold text-body">{name}</span>
      <span className="text-sm text-ink-3">{row.currency}</span>
      <span className="text-sm text-ink-2">{settled
        ? row.status==='verified'?t('账单已核实','Verified by statement'):t('已手动确认','Confirmed manually')
        : t(`${row.transaction_count} 笔记录`,`${row.transaction_count} entries`)}</span>
    </div>
    <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2 text-sm text-ink-2">
      <span>{card?t('账面欠款','Amount owed'):t('账面余额','Book balance')} <Amount raw={row.book_balance} unit={row.currency} tone="neutral"/></span>
      {row.actual_balance!=null && <span>{label} <Amount raw={row.actual_balance} unit={row.currency} tone="neutral"/></span>}
      {row.status==='difference' && row.difference!=null && <span>{t('差额','Difference')} <Amount raw={row.difference} unit={row.currency}/></span>}
    </div>
    {row.status==='opening_missing'
      ? <Button className="justify-self-start" size="sm" variant="outline" onClick={viewAccount} disabled={locked}>{t('补填期初','Enter opening balance')}</Button>
      : row.issue && row.issue.code!=='manual_csv_pending' && (row.status!=='missing' || !row.can_confirm) && <p className="m-0 text-sm text-warn">{t(row.issue.detail, reviewMessages.get(row.issue.detail) ?? row.issue.detail)}</p>}
    {row.can_confirm && (settled && !edit
      ? <Button variant="link" size="sm" className="justify-self-start px-0 text-table" onClick={()=>setEdit(true)} disabled={locked}>{t('重新核对','Review again')}</Button>
      : <div className="flex flex-wrap items-end gap-3">
        <Field label={label}>
          <Input className="w-44 max-w-full" value={amount} disabled={locked} inputMode="decimal" onChange={e=>{setAmount(e.target.value);setError('')}}/>
        </Field>
        <Field label={t('本期流水','Activity')}>
          <FilterSelect value={activity} size="default" disabled={locked} label={t('本期流水','Activity')}
            placeholder={t('选择核对结果','Choose result')} items={[
              {value:'complete',label:t('已全部记录','All recorded')},
              {value:'no_activity',label:t('本期无交易','No transactions')},
              {value:'incomplete',label:t('还有遗漏','Missing entries')},
            ].filter(item=>row.allowed_activities?.includes(item.value as Activity) ?? true)} onChange={v=>{setActivity(v as Activity|'');setError('')}}/>
        </Field>
        <Button variant="outline" disabled={locked || !activity || !amount.trim()} loading={busy} onClick={()=>void save()}>
          {t('保存核对结果','Save review')}
        </Button>
      </div>)}
    {(row.status==='difference' || row.status==='incomplete' || activity==='incomplete') &&
      <div className="flex flex-wrap items-center gap-4">
        <Button size="sm" variant="link" className="px-0 text-table" disabled={locked} onClick={viewAccount}>{t('查看账户','View account')}</Button>
        {row.can_confirm && <ManualCsv accountId={row.account_id} month={month} disabled={locked} onSaved={onChanged}/>}
      </div>}
    {error && <div role="alert" className="text-sm text-neg">{error} <Button size="sm" variant="link" disabled={locked}
      onClick={()=>void onChanged()}>{t('重新读取','Reload')}</Button></div>}
  </div>
}
