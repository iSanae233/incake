import { FileInput } from 'lucide-react'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useI18n } from '../i18n'
import { ApiError, publicErrorMessage } from '../api/errors'
import { readContext, refreshReadData, subscribeReads } from '../api/readCache'
import { manualTargets, manualTemplate, readBatch, type ManualTarget, type Batch, type Decision, type ManualLine, type Purpose } from '../api/manualCsv'
import { goCorrection } from '../lib/correctionUi'
import { Amount } from './Amount'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Input } from './ui/input'
import { Field } from './Field'
import { MonthInput, localMonth } from './MonthInput'
import { FilterSelect } from './layout/FilterSelect'

type Props = { accountId?: string; month?: string; onSaved?: () => void; disabled?: boolean }

export function ManualCsv(props: Props) {
  const [open, setOpen] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const accountDetail = props.accountId && !props.month
  const scope = useSyncExternalStore(subscribeReads, readContext)
  const {t} = useI18n()
  useEffect(() => { setOpen(false); setBlocked(false) }, [scope, props.accountId, props.month])
  return <>
    <Button type="button" size="sm" variant="outline" disabled={props.disabled}
      onClick={() => setOpen(true)}>{accountDetail && <FileInput aria-hidden="true"/>}{t('批量补记', 'Add from CSV')}</Button>
    {open && <Dialog open onOpenChange={v => { if (!blocked) setOpen(v) }}>
      <DialogContent scrollable showCloseButton={!blocked} className="sm:max-w-2xl sm:p-7" aria-describedby={undefined}>
        <BatchForm key={scope} {...props} scope={scope} block={setBlocked} close={() => setOpen(false)} />
      </DialogContent>
    </Dialog>}
  </>
}

function Choice({line, selected, choose, disabled}: {
  line: ManualLine; selected?: Decision; choose: (decision?: Decision) => void; disabled: boolean
}) {
  const {t} = useI18n()
  const kinds: Record<Purpose, string> = {income:t('收入','Income'), expense:t('支出','Expense'),
    refund:t('退款','Refund'), transfer:t('转账','Transfer'), skip:t('跳过','Skip')}
  const targets = line.choices.find(c => c.kind === selected?.kind)?.options ?? []
  return <div className="grid min-w-0 gap-2 sm:grid-cols-2">
    <div className="flex min-w-0 flex-wrap justify-between gap-x-4 gap-y-1 sm:col-span-2">
      <span className="min-w-0 [overflow-wrap:anywhere]">{line.description}</span>
      <Amount raw={line.amount} />
      <span className="w-full text-min text-ink-3">{line.date}
        {line.duplicate && <span className="ml-3 text-warn">{line.comparison === 'changed'
          ? t('与上次记录有差异','Changed since last upload') : t('可能重复，请核对','Possible duplicate')}</span>}</span>
      {!!line.candidates?.length && <details className="w-full text-sm text-ink-2">
        <summary className="cursor-pointer">{t('对照上次记录','Compare earlier entries')}</summary>
        {line.candidates.map(c => <p key={c.row} className="my-2 flex flex-wrap items-baseline gap-x-3"><time>{c.date}</time><bdi className="wrap-anywhere">{c.description}</bdi> <Amount raw={c.amount}/></p>)}
      </details>}
    </div>
    <FilterSelect label={t('用途','Purpose') + ' ' + line.row} value={selected?.kind ?? ''}
      className="w-full" size="default" disabled={disabled}
      items={line.choices.map(c => ({value:c.kind, label:kinds[c.kind]}))}
      placeholder={t('选择用途','Choose purpose')} onChange={kind => choose(kind ? {row:line.row, kind:kind as Purpose} : undefined)} />
    {selected && selected.kind !== 'skip' && <FilterSelect label={t('科目或账户','Category or account') + ' ' + line.row}
      className="w-full" size="default" wrapLabels disabled={disabled}
      value={selected.category ?? selected.to_account ?? ''} items={targets}
      placeholder={selected.kind === 'transfer' ? t('选择对方账户','Choose other account') : t('选择分类','Choose category')}
      onChange={v => choose({...selected, [selected.kind === 'transfer' ? 'to_account' : 'category']:v})} />}
  </div>
}

function BatchForm({accountId, month: givenMonth, onSaved, scope, block, close}: Props & {
  scope:number; block:(v:boolean)=>void; close:()=>void
}) {
  const {t,locale} = useI18n()
  const [month,setMonth] = useState(givenMonth ?? localMonth())
  const [accounts,setAccounts] = useState<ManualTarget[]>()
  const [id,setId] = useState(accountId ?? '')
  const [unit,setUnit] = useState('')
  const [file,setFile] = useState<File>()
  const [busy,setBusy] = useState(false)
  const [failure,setFailure] = useState('')
  const [retry,setRetry] = useState(0)
  const [batch,setBatch] = useState<Batch>()
  const [reason,setReason] = useState('')
  const [unknown,setUnknown] = useState<'receipt'|'retry'>()
  const [selected,setSelected] = useState<Record<number,Decision|undefined>>({})
  const input = useRef<HTMLInputElement>(null)
  const sending = useRef(false)
  const header = useRef<HTMLHeadingElement>(null)
  const target = accounts?.find(a => a.account_id === id)
  const accountLabel = (a: ManualTarget) => accounts?.some(b => b.name === a.name && b.account_id !== a.account_id)
    ? a.name + ' ' + a.account_id : a.name
  const currency = target?.currencies.length === 1 ? target.currencies[0]! : unit
  const reset = () => { setBatch(undefined); setSelected({}); setReason(''); setFailure('') }
  useEffect(() => {
    let live = true
    manualTargets(month).then(result => {
      if (live && readContext() === scope) setAccounts(result.accounts)
    }).catch(e => { if (live) setFailure(publicErrorMessage(e,t('无法读取账户','Cannot load accounts'))) })
    return () => { live = false }
  }, [month, retry, scope])
  const done = batch?.mode === 'posted' || batch?.mode === 'draft'
  const correction = Boolean(batch?.affected_months.length)
  const decisions = (batch?.rows ?? []).flatMap(r => selected[r.row] ?? [])
  const ready = target && currency && file && (!batch || (decisions.length === batch.rows.length
    && decisions.every(d => d.kind === 'skip' || d.category || d.to_account) && decisions.some(d => d.kind !== 'skip')))
  async function send(compare?:string) {
    if (!target || !currency || !file || (!ready && compare === undefined) || sending.current || readContext() !== scope) return
    const action = compare !== undefined ? 'preview' : unknown === 'receipt' ? 'receipt' : batch?.preview_token ? 'confirm' : 'preview'
    sending.current = true; setBusy(true); block(true); setFailure('')
    try {
      const data = await readBatch(action, {month,target,currency,file,decisions,reason,preview:batch,compare})
      if (readContext() !== scope) return
      setUnknown(undefined); setBatch(data)
      if (data.recovery) {
        setSelected(Object.fromEntries(data.recovery.decisions.map(d=>[d.row,d])))
        setReason(data.recovery.reason)
      }
      if (data.mode === 'draft' || data.mode === 'posted') {
        void refreshReadData()
        onSaved?.()
      }
      header.current?.scrollIntoView({block:'nearest'})
    } catch (e) {
      if (readContext() !== scope) return
      const error = e instanceof ApiError ? e : null
      const body = error?.body as {code?:string;row?:number}|null
      const uncertain = !error?.status || error.status >= 500 || body?.code === 'batch_uncertain'
      if (action === 'receipt' && body?.code === 'batch_receipt_missing') setUnknown('retry')
      else if (action !== 'preview' && uncertain) setUnknown('receipt')
      else if (body?.code === 'batch_stale') {setUnknown(undefined);reset()}
      setFailure((body?.row ? t('第 ' + body.row + ' 行，','Row ' + body.row + ', ') : '') +
        publicErrorMessage(e, t('暂时无法核实，请重试。','Could not verify the result. Try again.')))
    } finally {
      sending.current=false; setBusy(false); block(false)
    }
  }
  async function download() {
    setFailure('')
    try {
      const r = await manualTemplate(locale === 'en' ? 'en' : 'zh')
      if (r === 'exists') setFailure(t('文件已存在，请另选名称。','Choose a new filename.'))
      else if (r === 'error') setFailure(t('无法保存模板。','Could not save the template.'))
    } catch (e) { setFailure(publicErrorMessage(e,t('未能下载模板。','Could not download template.'))) }
  }
  const recovery = batch?.recovery
  const action = unknown === 'receipt' ? t('核实结果','Check result') : unknown ? t('重试原提交','Retry original submission')
    : recovery ? t(`继续补记剩余 ${recovery.remaining_rows.length} 行`, `Resume ${recovery.remaining_rows.length} remaining rows`)
    : batch?.preview_token ? correction ? t('保存更正草稿','Save correction draft') : t('确认补记','Confirm entries')
    : batch ? t('核对补记内容','Review changes') : t('预览记录','Preview entries')
  return <>
    <DialogHeader><DialogTitle ref={header}>{done ? batch.mode === 'draft' ? t('更正草稿已保存','Correction draft saved')
      : t('已补记 ' + batch.entry_ids.length + ' 笔',batch.entry_ids.length + ' entries recorded') : t('批量补记','Add from CSV')}</DialogTitle></DialogHeader>
    {!batch && <div className="grid min-w-0 gap-5">
      <div className="flex flex-wrap gap-4">
        <Field label={t('记账月份','Month')}><MonthInput value={month} disabled={busy || !!givenMonth} onChange={value => {
          if (value === month) return
          reset(); setAccounts(undefined); setId(accountId ?? ''); setUnit(''); setMonth(value)
        }}/></Field>
        <Field label={t('账户','Account')}>
          <FilterSelect size="default" className="w-full" wrapLabels label={t('记入账户','Account')} disabled={busy || !!accountId || !accounts}
            placeholder={t('选择账户','Choose account')} value={target?.account_id ?? ''}
            items={(accounts ?? []).map(a => ({value:a.account_id,label:accountLabel(a)}))}
            onChange={v => { reset();setId(v);setUnit('') }} />
        </Field>
        {target && <Field label={t('币种','Currency')}><FilterSelect value={currency} size="default"
          className="w-full" label={t('币种','Currency')} placeholder={t('选择币种','Select currency')}
          items={target.currencies.map(v=>({value:v,label:v}))} disabled={busy || target.currencies.length===1} onChange={setUnit}/></Field>}
      </div>
      {accounts && (!accounts.length || (accountId && !target)) && <p className="text-sm text-ink-2">{t('本月没有可补记的账户。','No eligible account this month.')}</p>}
      <div className="flex flex-wrap items-center gap-3">
        <input ref={input} type="file" accept=".csv" hidden onChange={event => {
          const next = event.target.files?.[0]; event.target.value=''
          if (next) {reset(); setFile(next)}
        }} />
        <Button variant="outline" size="sm" disabled={busy} onClick={()=>input.current?.click()}>{file?t('更换文件','Change file'):t('选择 CSV 文件','Choose CSV file')}</Button>
        {file ? <bdi className="min-w-0 [overflow-wrap:anywhere]">{file.name}</bdi> :
          <button type="button" className="text-sm font-bold text-forest" onClick={()=>void download()}>{t('下载标准表','Download template')}</button>}
      </div>
      {target && <p className="m-0 text-sm text-ink-2">{target.product==='credit_card'
        ? t('消费填负数，退款和还款填正数。','Use negative amounts for purchases and positive amounts for refunds and repayments.')
        : t('到账填正数，扣款填负数。','Use positive amounts for deposits and negative amounts for withdrawals.')}</p>}
    </div>}
    {batch && <p className="m-0 flex flex-wrap gap-x-3 text-sm text-ink-2"><bdi className="wrap-anywhere">{target && accountLabel(target)}</bdi><span>{currency}</span><time>{month}</time></p>}
    {batch && !done && <>
      {correction && <p className="m-0 text-sm text-warn">{t('涉及已出具报表的月份，先保存更正草稿。','Save a correction draft for issued reports.')} {batch.affected_months.join('、')}</p>}
      {recovery && <p role="status">{t(`上次已保存 ${recovery.completed_rows.length} 行，继续时只补剩余记录。`,`${recovery.completed_rows.length} rows already saved. Only remaining entries will be added.`)}</p>}
      {!recovery && !!batch.previous_batches?.length && <Field label={t('对照上次补记','Compare previous uploads')}>
        <FilterSelect className="w-full" label={t('选择对照批次','Choose previous upload')} size="default"
          placeholder={t('不对照','No comparison')} disabled={busy || !!unknown}
          items={batch.previous_batches.map((b,i)=>({value:b.batch_id,label:t(`第 ${batch.previous_batches!.length-i} 批 ${b.count} 行`,`Batch ${batch.previous_batches!.length-i} ${b.count} rows`)}))}
          value={batch.compare_batch_id ?? ''} onChange={v=>void send(v)}/>
      </Field>}
      {!!batch.missing?.length && <details className="text-sm text-ink-2">
        <summary className="cursor-pointer">{t(`上次有 ${batch.missing.length} 行未出现在本表，原记录保留`,`${batch.missing.length} previous rows absent here will be kept`)}</summary>
        {batch.missing.map(r=><p key={r.row} className="my-2 flex flex-wrap items-baseline gap-x-3"><time>{r.date}</time><bdi className="wrap-anywhere">{r.description}</bdi> <Amount raw={r.amount}/></p>)}
      </details>}
      <div className="grid min-w-0 gap-6">{batch.rows.map(line =>
        <Choice key={line.row} line={line} selected={selected[line.row]} disabled={busy || !!unknown || !!recovery}
          choose={v=>{setSelected(old=>({...old,[line.row]:v}));setBatch({...batch,preview_token:null});setFailure('')}}/>)}</div>
      {correction && <Field label={t('更正原因','Reason for correction')}>
        <Input value={reason} disabled={busy || !!unknown || !!recovery} onChange={e=>setReason(e.target.value)}/>
      </Field>}
    </>}
    {failure && <div role="alert" className="text-sm text-neg">{failure} {!accounts && <Button size="sm" variant="outline" onClick={()=>{setFailure('');setRetry(v=>v+1)}}>{t('重新读取','Reload')}</Button>}</div>}
    <DialogFooter>
      {done ? <Button onClick={()=>{close(); if(batch.correction_id) goCorrection(batch.correction_id)}}>{batch.correction_id?t('查看更正草稿','View correction draft'):t('完成','Done')}</Button> : <>
        {batch && !unknown && <Button variant="outline" disabled={busy} onClick={reset}>{t('重新选择','Start over')}</Button>}
        <Button disabled={busy || !ready} loading={busy} onClick={()=>void send()}>{action}</Button>
      </>}
    </DialogFooter>
  </>
}
