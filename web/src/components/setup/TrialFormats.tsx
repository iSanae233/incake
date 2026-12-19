import { type ComponentType, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ChevronRight, FileSpreadsheet, Landmark, Search } from 'lucide-react'
import { Field } from '../Field'
import { DisclosureRow } from '../Collapse'
import { Checkbox } from '../ui/checkbox'
import { canImport, ColumnMap, FormatConflicts, TrialCurrency, TrialLayout, trialName,
  type Trial, type FormatConflict } from './TrialLayout'
import { ApiError } from '../../api/errors'
import { directoryPath, type FormatTarget } from '../../api/statementFormats'
import { postForm, requestJson } from '../../api/transport'
import { useI18n } from '../../i18n'
import { formatSourceAmount } from '../../lib/presentation/amount'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { DialogHeader, DialogTitle } from '../ui/dialog'
import { readContext, invalidateReadPaths } from '../../api/readCache'
import { monthApi } from '../../api/months'
import type { StatementSummary } from '../../api/sourceTypes'
import type { UploadResult } from '../../api/types'
import { sameReceipt } from '../upload/StatementPreview'
import { targetLabel } from './FormatTrial'
import { MonthInput } from '../MonthInput'
import { ImportRows, type CsvEntry } from './ImportRows'
import { Input } from '../ui/input'

type Source = { repository: string; commit: string; path?: string; license: string; notice: string; changes: string }
type Directory = { ready: boolean; formats: Trial[]; digest: string; sources: Record<string, Source> }
type Preview = {
  format_conflicts?: FormatConflict[]
  currency: string
  count: number
  observed: {start: string; end: string}
  inflow: string
  outflow: string
  sample: CsvEntry[]
  review?: Review
}
type Review = {
  format_conflicts?: FormatConflict[]
  account_id: string
  account_name: string
  month: string
  product: string
  can_save: boolean
  preview_token: string
  header: string[] | null
  identity_hint: string | null
  entries: CsvEntry[]
  statement_summary: StatementSummary
  replace_version?: string
}
export type CsvAccountComponent = ComponentType<{name:string; onAdded:()=>void}>

type Destination = {
  createAccount?: CsvAccountComponent
  onAdded?: () => void
  picker: boolean
  accounts: FormatTarget[]
  accountId?: string
  month?: string
  setWorking: (value: boolean) => void
  onSaved: (month: string) => void
  disabled: boolean
}
const normalize = (s: string) => s.normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

export function TrialFormats({ initial, back, ...destination }: Destination & {initial: string; back: () => void}) {
  const { disabled } = destination
  const { t } = useI18n()
  const [term, search] = useState(initial)
  const [catalog, setCatalog] = useState<Directory>()
  const [failed, fail] = useState(false)
  const [selected, choose] = useState<Trial>()
  const [file,setFile] = useState<File>()
  const [attempt,retry] = useState(0)
  const list = useRef<HTMLUListElement>(null)
  const origin = useRef<{top:number;index:number} | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  useLayoutEffect(() => {
    if (selected) {
      const dialog = heading.current?.closest('[role="dialog"]')
      if (dialog) dialog.scrollTop = 0
      heading.current?.focus({preventScroll:true})
    } else if (list.current && origin.current) {
      list.current.scrollTop = origin.current.top
      list.current.querySelectorAll('button')[origin.current.index]?.focus({preventScroll:true})
    }
  },[selected])
  const open = (item: Trial, index:number) => {
    origin.current = {top:list.current?.scrollTop ?? 0,index}
    choose(item)
  }
  const toList = () => { choose(undefined); setFile(undefined) }
  useEffect(() => {
    const controller = new AbortController()
    requestJson<Directory>(directoryPath + '/trials', {signal: controller.signal}).then(result => {
      if (!controller.signal.aborted) setCatalog(result)
    }).catch(() => { if (!controller.signal.aborted) fail(true) })
    return () => controller.abort()
  }, [attempt])
  const words = term.trim().split(/\s+/).map(normalize)
  const matches = catalog?.formats.filter(f => {
    const label = normalize([f.name, f.locator, f.source].join(' '))
    return words.every(word => label.includes(word))
  })
  return <>
    <DialogHeader className="flex-row items-center justify-between gap-2 pr-10">
      <DialogTitle ref={heading} tabIndex={-1} className="min-w-0 wrap-anywhere outline-none">
        {selected ? trialName(selected) : t('社区 CSV 格式', 'Community CSV formats')}
      </DialogTitle>
      <Button type="button" size="sm" variant="link" disabled={disabled} onClick={selected ? toList : back}>
        {t('返回', 'Back')}</Button>
    </DialogHeader>
    {failed ? <div role="alert">{t('无法加载账单格式。', 'Could not load statement formats.')}
      <Button type="button" variant="link" onClick={() => {fail(false);retry(n => n+1)}}>{t('重试','Retry')}</Button></div>
      : !catalog || !matches ? <p role="status" className="m-0">{t('正在读取…', 'Loading…')}</p>
      : selected ? <ReadTrial key={selected.format_id} item={selected} catalog={catalog} {...destination}
          file={file} setFile={setFile} toList={toList} onSwitch={id => {
            const next = catalog.formats.find(row => row.format_id === id)
            if (next) choose(next)
            else toList()
          }}/>
      : <>
        <div className="relative">
          <Search aria-hidden="true" className="pointer-events-none absolute top-3 left-3 size-4 text-ink-3"/>
          <Input type="search" value={term} onChange={e => {search(e.target.value); if (list.current) list.current.scrollTop=0}}
            className="border-transparent bg-bg-neutral pl-10" autoComplete="off"
            aria-label={t('搜索银行、地区或来源', 'Search by bank, region or source')} placeholder={t('搜索银行或机构', 'Search banks or institutions')}/>
        </div>
        <p role="status" className="m-0 text-sm text-ink-3">
          {matches.length ? t(matches.length + ' 种格式', matches.length === 1 ? '1 format' : matches.length + ' formats')
            : t('无匹配格式', 'No matching formats')}
        </p>
        <ul ref={list} className="m-0 grid max-h-[54dvh] min-w-0 list-none overflow-y-auto overscroll-contain p-1">
          {matches.map((f,i) => <li key={f.format_id} className="flex min-w-0 items-center gap-1 rounded-input hover:bg-bg-neutral">
            <button type="button" disabled={disabled} onClick={() => open(f,i*2)}
              className="flex min-h-16 min-w-0 flex-1 items-center gap-2 rounded-input px-1 py-2 text-left text-table focus-visible:outline-forest sm:gap-3">
              <span className="grid size-9 shrink-0 place-items-center rounded-input bg-bg-neutral text-forest"><Landmark aria-hidden="true" className="size-5"/></span>
              <span className="grid min-w-0 gap-0.5">
                <strong className="wrap-anywhere">{trialName(f)}</strong>
                <span className="flex flex-wrap gap-x-2 text-sm text-ink-3">
                  <span>{f.template.layout.width} {t('列','columns')}</span>
                  <span>{f.has_header ? t('有表头','Header') : t('无表头','No header')}</span>
                  {!canImport(f) && <span className="text-warn">{t('仅预览','Preview only')}</span>}
                </span>
              </span>
            </button>
            <Button type="button" size="sm" variant="link" disabled={disabled} className="px-1"
              aria-label={t('查看示例 ','View example for ') + trialName(f)} onClick={() => open(f,i*2+1)}>
              {t('查看示例','View example')}<ChevronRight aria-hidden="true"/>
            </Button>
          </li>)}
        </ul>
      </>}
  </>
}

function ReadTrial({item, catalog, disabled, accounts, accountId, month: fixedMonth, setWorking, onSaved,
  file, setFile, toList, onSwitch, onAdded, picker, createAccount: NewAccount}:
  Destination & {item: Trial; catalog: Directory; file?:File; setFile:(file:File|undefined)=>void
    toList:()=>void; onSwitch:(id:string)=>void}) {
  const { t } = useI18n()
  const [owner, setOwner] = useState(accountId ?? '')
  const [period, setPeriod] = useState('')
  const [kind, setProduct] = useState('')
  const [unit, setCurrency] = useState('')
  const allowed = canImport(item)
  const choices = allowed ? accounts.filter(a => a.can_link && (!a.binding ||
    a.binding.confirmed_format && a.binding.format_id === item.format_id)) : []
  const labels = choices.map(a => targetLabel(a, t))
  const unique = choices.filter((_, i) => labels.indexOf(labels[i]!) === labels.lastIndexOf(labels[i]!))
  const target = (accountId ? choices : unique).find(a => a.account_id === owner)
  const month = fixedMonth || period || target?.start_month || ''
  const product = target?.product || kind
  const card = product === 'credit_card'
  const currency = target?.binding?.currency || (target?.currencies.length === 1 ? target.currencies[0]! : unit)
  const sending = useRef(false)
  const scope = readContext()
  const [encoding, setEncoding] = useState('utf-8-sig')
  const [decimal, setDecimal] = useState('.')
  const [confirmed, confirm] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const [accepted, accept] = useState(false)
  const [result, show] = useState<Preview>()
  const [busy, setBusy] = useState(false)
  const [error, warn] = useState('')
  const { layout, columns: c } = item.template
  const source = catalog.sources[item.source]
  const conditional = item.assumptions.length > 0
  const ready = file && product && (!(target || item.needs_currency) || /^[A-Z]{3}$/.test(currency))
    && (!conditional || confirmed) && (!target || month >= target.start_month)
  const locked = disabled || busy || !catalog.ready
  const reset = () => { show(undefined); warn(''); accept(false) }
  const change = (update: (s: string) => void) => (s: string) => { reset(); update(s) }
  const payload = (file: File) => {
    const form = new FormData()
    for (const [key, value] of Object.entries({product, encoding, decimal, digest: catalog.digest, format_id: item.format_id})) {
      form.set(key, value)
    }
    if (target) {
      form.set('account_id', target.account_id)
      form.set('month', month)
    }
    if (target || item.needs_currency) form.set('currency', currency)
    if (conditional) form.set('confirmed', 'yes')
    form.set('file', file)
    return form
  }
  const preview = async () => {
    if (locked || !file || !ready || readContext() !== scope) return
    reset()
    setBusy(true)
    try {
      if (!target) {
        show(await postForm<Preview>(directoryPath + '/trial-preview', payload(file), () => undefined))
        return
      }
      const review = await postForm<Review>(directoryPath + '/import-preview', payload(file), () => undefined)
      const summary = review.statement_summary
      if (!review.can_save || !review.preview_token || review.month !== month || review.account_id !== owner
        || review.product !== product || summary.currency !== currency || summary.format_id !== item.format_id
        || !summary.binding_digest || !summary.file_sha256 || !summary.observed || !summary.inflow || !summary.outflow
        || (review.identity_hint != null && !/^\*{4}[^\r\n]{4}$/u.test(review.identity_hint))
        || review.entries.length !== summary.transaction_count) throw new Error()
      show({review, format_conflicts:review.format_conflicts, sample: review.entries, count: summary.transaction_count, currency,
        inflow: summary.inflow, outflow: summary.outflow, observed: summary.observed})
    } catch (err) {
      warn(err instanceof ApiError && err.status > 0 && err.status < 500
        ? t(err.detail, 'Check the account, month, currency and CSV layout.')
        : t('无法预览此文件。', 'Could not preview this file.'))
    } finally { setBusy(false) }
  }
  const review = result?.review
  const outside = review?.statement_summary.outside_month_count
  const conflicts = result?.format_conflicts ?? []
  const needsCheck = conflicts.length > 0
  const save = async () => {
    if (!file || !ready || locked || sending.current || !target || !review || review.account_id !== owner
      || review.product !== product || review.statement_summary.currency !== currency || (needsCheck && !accepted)
      || review.month !== month || scope !== readContext()) return
    const form = payload(file)
    form.set('preview_token', review.preview_token)
    if (needsCheck) form.set('confirm_format_id',item.format_id)
    if (review.replace_version) form.set('replace_version', review.replace_version)
    sending.current = true
    setWorking(true)
    try {
      const reply = await postForm<UploadResult>(directoryPath + '/import-confirm', form, () => undefined)
      if (reply?.account_id !== owner || !reply.version ||
          !sameReceipt(review.statement_summary, reply.statement_summary)) throw new Error()
    } catch (err) {
      if (scope !== readContext()) return
      if (err instanceof ApiError && err.status > 0 && err.status < 500) {
        show(undefined)
        warn(t(err.detail, 'The statement or account changed. Preview again.'))
        return
      }
      const state = await monthApi.uploads(month).catch(() => null)
      const matches = state?.month === month ? state.channels.filter(row => row.community_csv &&
        row.account_id === owner && row.file && sameReceipt(review.statement_summary, row.statement_summary)) : []
      if (matches.length !== 1) {
        show(undefined)
        warn(t('请先核实上传结果。', 'Check the upload status first.'))
        return
      }
    } finally {
      sending.current = false
      setWorking(false)
    }
    if (scope !== readContext()) return
    for (const path of [directoryPath, '/api/setup', '/api/booking', '/api/months', '/api/uploads']) invalidateReadPaths(path)
    onSaved(month)
  }
  const noTarget = accountId ? !target : !unique.length
  const chooseFile = (next?: File) => {
    if (!next) return
    reset()
    confirm(false)
    setFile(undefined)
    if (next.size > 4*1024*1024) warn(t('文件不能超过 4 MB。','The maximum file size is 4 MB.'))
    else if (!next.size || !next.name.toLowerCase().endsWith('.csv')) warn(t('请选择非空 CSV 文件。','Choose a non-empty CSV file.'))
    else setFile(next)
  }
  return <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 text-table">
    {!file && <TrialLayout item={item}/>}
    {!allowed && <span className="text-warn">{t('账号列有歧义，仅预览', 'Preview only. Ambiguous account columns.')}</span>}
    {!catalog.ready && <p role="alert" className="m-0 text-warn">
      {t('账单预览暂不可用。', 'Statement preview unavailable.')}</p>}
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
      <input type="file" ref={input} hidden aria-label={t('CSV 账单','CSV statement')} accept=".csv,text/csv"
        disabled={locked} onChange={e => { chooseFile(e.target.files?.[0]); e.target.value='' }}/>
      {file && <bdi className="min-w-0 font-bold wrap-anywhere">{file.name}</bdi>}
      {file && fixedMonth && <time className="text-sm text-ink-3">{fixedMonth}</time>}
      <Button type="button" variant={file?'outline':'default'} size={file?'sm':'default'}
        disabled={locked} onClick={() => input.current?.click()}>
        <FileSpreadsheet aria-hidden="true"/>{file ? t('更换文件','Change file'):t('选择文件','Choose file')}
      </Button>
      {!file && <span className="text-sm text-ink-3">{t('CSV，单账户、单币种，最大 4 MB','CSV from one account in one currency, up to 4 MB')}</span>}
    </div>
    {file && <>
      <ColumnMap item={item} header={review?.header}/>
      {layout.reverse && <span>{t('此格式会将金额正负号反转。','This format reverses the sign of amounts.')}</span>}
      {allowed && !accountId && unique.length < choices.length && <span>{t('同名账户请从详情页导入。','Open the account to import for identical names.')}</span>}
      {allowed && noTarget && <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span>{picker ? t('先预览账单，添加账户后再导入。','Preview now and import after adding the account.')
          : t('暂无可关联账户，仅预览', 'Preview only. No eligible account.')}</span>
        {NewAccount && onAdded && !accountId && !locked && <NewAccount name={trialName(item)} onAdded={() => {reset();onAdded()}}/>}
      </div>}
      <div className="flex flex-wrap items-end gap-3">
        {allowed && !accountId && unique.length > 0 && <div className="min-w-0 max-w-sm flex-1 basis-64">
          <Field label={t('导入到账户','Import into')}>
            <FilterSelect label={t('目标账户','Target account')}
              className="w-full min-h-8 py-1 whitespace-normal data-[size=compact]:h-auto *:data-[slot=select-value]:line-clamp-none *:data-[slot=select-value]:whitespace-normal *:data-[slot=select-value]:wrap-anywhere"
              placeholder={t('选择账户','Choose account')} value={owner} disabled={locked}
              items={unique.map(a => ({value:a.account_id, label:targetLabel(a,t)}))} wrapLabels
              onChange={change(id => { setOwner(id); setPeriod(''); setCurrency(''); setProduct(''); confirm(false) })}/>
          </Field>
        </div>}
        {target && <>
          {accountId && <strong className="wrap-anywhere">{targetLabel(target,t)}</strong>}
          {!fixedMonth && <MonthInput label={t('账单月份','Statement month')} value={month} min={target.start_month}
            disabled={locked} onChange={change(setPeriod)} size="compact"/>}
          {month < target.start_month && <span role="alert">{t('可从 ' + target.start_month + ' 起导入', 'Imports start in ' + target.start_month)}</span>}
          {target.currencies.length > 1 && !target.binding && <Field label={t('结算币种','Settlement currency')}>
            <FilterSelect label={t('结算币种','Settlement currency')} value={unit} disabled={locked}
              placeholder={t('选择币种','Choose currency')}
              items={target.currencies.map(code => ({value:code,label:code}))} onChange={change(setCurrency)}/>
          </Field>}
        </>}
        {!target && noTarget && <>
          <Field label={t('账户类型','Account type')}>
            <FilterSelect label={t('账户类型','Product')} placeholder={t('选择账户类型','Choose account type')} value={product} disabled={locked}
              onChange={change(setProduct)} items={[{value:'deposit', label:t('存款账户','Deposit account')},{value:'credit_card', label:t('信用卡','Credit card')}]}/>
          </Field>
          {item.needs_currency && <div className="min-w-0 flex-1 basis-32"><Field label={t('币种','Currency')}>
            <TrialCurrency value={currency} disabled={locked} onChange={change(setCurrency)}/>
          </Field></div>}
        </>}
      </div>
      <DisclosureRow compact title={t('读取选项','Reading options')}>
        <div className="mt-2 flex flex-wrap gap-3">
          <Field label={t('编码','Encoding')}><FilterSelect label={t('编码','Encoding')} placeholder="" value={encoding} disabled={locked} onChange={change(setEncoding)}
            items={[{value:'utf-8-sig',label:'UTF-8'},{value:'cp1252',label:'Windows-1252'}]}/></Field>
          <Field label={t('金额格式','Number format')}><FilterSelect label={t('小数点','Decimal mark')} placeholder="" value={decimal} disabled={locked} onChange={change(setDecimal)}
            items={[{value:'.',label:'1.25'},{value:',',label:'1,25'}]}/></Field>
        </div>
      </DisclosureRow>
      {conditional && <label className="flex items-start gap-2">
        <Checkbox className="mt-0.5" checked={confirmed} disabled={locked} onCheckedChange={value => { reset(); confirm(value) }}/>
        <span>{[
          c.identity_check !== undefined && t('两列均为本方账号','Both identifiers belong to my account'),
          item.assumptions.includes('currency_name_unverified') && t('币种为三位大写字母','Currency codes use three uppercase letters')
        ].filter(Boolean).join(t('，', '. '))}</span>
      </label>}
      {!result && <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={locked || !ready} loading={busy} onClick={preview}>{t('预览','Preview')}</Button>
        <Button type="button" variant="link" disabled={disabled || busy} onClick={toList}>{t('换个格式','Change format')}</Button>
      </div>}
    </>}
    {error && <p className="m-0 text-neg" role="alert">{error}</p>}
    {result && <section className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
      <div role="status" className="flex flex-wrap gap-x-3 gap-y-1 font-bold">
        <span>{result.observed.start}{result.observed.end !== result.observed.start && ' — ' + result.observed.end}</span>
        <span>{result.count} {t('笔',result.count === 1 ? 'entry' : 'entries')}</span>
        {review?.identity_hint && <span className="wrap-anywhere">{review.identity_hint}</span>}
      </div>
      {!!outside && <span>{t('已排除其他月份 ' + outside + ' 笔', 'Outside this month: ' + outside)}</span>}
      <ImportRows rows={result.sample} count={result.count} currency={result.currency}/>
      <div className="flex flex-wrap gap-x-6 gap-y-1 wrap-anywhere">
        <span>{card ? t('还款及退款 ', 'Repayments and refunds ') : t('收入 ', 'Inflow ')}{formatSourceAmount(result.inflow,result.currency)}</span>
        <span>{card ? t('消费及费用 ', 'Purchases and fees ') : t('支出 ', 'Outflow ')}{formatSourceAmount(result.outflow,result.currency)}</span>
      </div>
      {needsCheck && <FormatConflicts item={item} conflicts={conflicts} accepted={accepted} disabled={locked}
        onSwitch={onSwitch} onAccept={review && target ? accept : undefined}/>}
      {review && target && <div className="flex flex-wrap items-center gap-2">
        {review.replace_version && <span className="text-warn">{t('将替换本月原件', 'Replaces this month’s statement')}</span>}
        <Button type="button" variant={review.replace_version ? 'danger' : 'default'} disabled={locked || (needsCheck && !accepted)}
          onClick={() => void save()}>{review.replace_version ? t('确认替换','Confirm replacement') : t('确认导入','Confirm import')}</Button>
        <Button type="button" variant="link" disabled={disabled} onClick={toList}>{t('换个格式','Change format')}</Button>
      </div>}
    </section>}
    {source && <DisclosureRow compact title={t('格式来源与许可','Source and license')} className="wrap-anywhere text-sm text-ink-2">
      <p>{item.source}　{source.license}</p>
      <p>{source.repository}　{source.commit}　{source.path}　{item.locator}</p>
      <p>{source.changes}</p>
      <p className="whitespace-pre-wrap">{source.notice}</p>
    </DisclosureRow>}
  </div>
}
