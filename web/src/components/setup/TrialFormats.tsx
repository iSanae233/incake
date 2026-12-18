import { useEffect, useRef, useState } from 'react'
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

type Trial = {
  format_id: string
  can_import: boolean
  name: string
  source: string
  locator: string
  has_header: boolean
  needs_currency: boolean
  date_example: string
  assumptions: string[]
  template: {
    delimiter: string
    layout: { width: number; skip: number; footer: number; reverse: boolean }
    columns: { description?: number; booking_date: number; currency?: number; identity?: number; identity_check?: number
      delta?: number; debit?: number; credit?: number }
  }
}
type Source = { repository: string; commit: string; path?: string; license: string; notice: string; changes: string }
type Directory = { ready: boolean; formats: Trial[]; digest: string; sources: Record<string, Source> }
type Preview = {
  currency: string
  count: number
  observed: {start: string; end: string}
  inflow: string
  outflow: string
  sample: CsvEntry[]
  review?: Review
}
type Review = {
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
type Destination = {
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
  useEffect(() => {
    const controller = new AbortController()
    requestJson<Directory>(directoryPath + '/trials', {signal: controller.signal}).then(result => {
      if (!controller.signal.aborted) setCatalog(result)
    }).catch(() => { if (!controller.signal.aborted) fail(true) })
    return () => controller.abort()
  }, [])
  const words = term.trim().split(/\s+/).map(normalize)
  const matches = catalog?.formats.filter(f => {
    const label = normalize([f.name, f.locator, f.source].join(' '))
    return words.every(word => label.includes(word))
  })
  return <>
    <DialogHeader className="flex-row items-center justify-between gap-2 pr-10">
      <DialogTitle className="min-w-0 wrap-anywhere">{selected?.name.replaceAll(' · ', ' ') ?? t('社区 CSV 格式', 'Community CSV formats')}</DialogTitle>
      <Button type="button" size="sm" variant="link" disabled={disabled} onClick={selected ? () => choose(undefined) : back}>
        {t('返回', 'Back')}</Button>
    </DialogHeader>
    {failed ? <p role="alert">{t('无法加载账单格式。', 'Could not load statement formats.')}</p>
      : !catalog || !matches ? <p role="status">{t('正在读取…', 'Loading…')}</p>
      : selected ? <ReadTrial item={selected} catalog={catalog} {...destination}/>
      : <>
        <Input type="search" value={term} onChange={e => search(e.target.value)} autoComplete="off"
          aria-label={t('搜索银行、地区或来源', 'Search by bank, region or source')} placeholder={t('银行、地区或来源', 'Bank, region or source')}/>
        <p role="status" className="m-0 text-sm text-ink-2">
          {matches.length ? t(matches.length + ' 种格式', matches.length === 1 ? '1 format' : matches.length + ' formats')
            : t('无匹配格式', 'No matching formats')}
        </p>
        <ul className="m-0 list-none overflow-y-auto p-0 max-h-[50dvh]">
          {matches.map(f => <li key={f.format_id}>
            <button type="button" disabled={disabled} className="grid w-full gap-1 rounded-input px-2 py-2 text-left text-table hover:bg-bg-neutral focus-visible:outline-forest"
              onClick={() => choose(f)}>
              <strong className="wrap-anywhere">{f.name.replaceAll(' · ', ' ')}</strong>
              {!f.can_import && <span className="text-min text-warn">{t('仅预览', 'Preview only')}</span>}
              <span className="text-ink-2">{[f.source, f.date_example,
                f.has_header ? t('有表头', 'Header') : t('无表头', 'No header')].join('　')}</span>
            </button>
          </li>)}
        </ul>
      </>}
  </>
}

function ReadTrial({item, catalog, disabled, accounts, accountId, month: fixedMonth, setWorking, onSaved}:
  Destination & {item: Trial; catalog: Directory}) {
  const { t } = useI18n()
  const [owner, setOwner] = useState(accountId ?? '')
  const [period, setPeriod] = useState('')
  const [kind, setProduct] = useState('')
  const [unit, setCurrency] = useState('')
  const choices = item.can_import ? accounts.filter(a => a.can_link && (!a.binding ||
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
  const [file, setFile] = useState<File>()
  const [result, show] = useState<Preview>()
  const [busy, setBusy] = useState(false)
  const [error, warn] = useState('')
  const { layout, columns: c, delimiter } = item.template
  const source = catalog.sources[item.source]
  const conditional = item.assumptions.length > 0
  const ready = file && product && (!(target || item.needs_currency) || /^[A-Z]{3}$/.test(currency))
    && (!conditional || confirmed) && (!target || month >= target.start_month)
  const locked = disabled || busy || !catalog.ready
  const reset = () => { show(undefined); warn('') }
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
    if (locked || !file || !ready) return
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
        || review.entries.length !== summary.transaction_count) throw new Error()
      show({review, sample: review.entries, count: summary.transaction_count, currency,
        inflow: summary.inflow, outflow: summary.outflow, observed: summary.observed})
    } catch (err) {
      warn(err instanceof ApiError && err.status > 0 && err.status < 500
        ? t(err.detail, 'Check the account, month, currency and CSV layout.')
        : t('无法预览此文件。', 'Could not preview this file.'))
    } finally { setBusy(false) }
  }
  const review = result?.review
  const outside = review?.statement_summary.outside_month_count
  const save = async () => {
    if (!file || locked || sending.current || !target || !review || review.account_id !== owner
      || review.month !== month || scope !== readContext()) return
    const form = payload(file)
    form.set('preview_token', review.preview_token)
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
  const column = (n: number) => [t('第 ' + (n+1) + ' 列', 'column ' + (n+1)), review?.header?.[n]].filter(Boolean).join(' ')
  return <div className="grid min-w-0 gap-3 text-table">
    {!item.can_import && <span className="text-warn">{t('账号列有歧义，仅预览', 'Preview only. Ambiguous account columns.')}</span>}
    {item.can_import && !accountId && unique.length > 0 && <FilterSelect label={t('目标账户','Target account')}
      className="w-full" placeholder={t('选择账户','Choose account')} value={owner} disabled={locked}
      items={unique.map(a => ({value:a.account_id, label:targetLabel(a,t)}))} wrapLabels
      onChange={change(id => { setOwner(id); setPeriod(''); setCurrency(''); setProduct('') })}/>}
    {item.can_import && !accountId && unique.length < choices.length && <span>{t('同名账户请从详情页导入。','Open the account to import for identical names.')}</span>}
    {item.can_import && (accountId ? !target : !choices.length) && <span>{t('暂无可关联账户，仅预览', 'Preview only. No eligible account.')}</span>}
    {target && <div className="flex flex-wrap items-center gap-2">
      {accountId && <strong className="wrap-anywhere">{targetLabel(target,t)}</strong>}
      {fixedMonth ? <time>{fixedMonth}</time> : <MonthInput label={t('账单月份','Statement month')} value={month} min={target.start_month}
        disabled={locked} onChange={change(setPeriod)} size="compact"/>}
      {month < target.start_month && <span role="alert">{t('可从 ' + target.start_month + ' 起导入', 'Imports start in ' + target.start_month)}</span>}
      {target.currencies.length > 1 && !target.binding && <FilterSelect label={t('结算币种','Settlement currency')}
        value={unit} disabled={locked} placeholder={t('选择币种','Choose currency')}
        items={target.currencies.map(code => ({value:code,label:code}))} onChange={change(setCurrency)}/>}
    </div>}
    {!catalog.ready && <p role="alert" className="m-0 text-warn">
      {t('账单预览暂不可用。', 'Statement preview unavailable.')}</p>}
    <div className="grid gap-1 wrap-anywhere text-ink-2">
      <span>{layout.width} {t('列', 'columns')}　{delimiter === '\t' ? 'Tab' : delimiter === ';' ? t('分号','Semicolon') : t('逗号','Comma')}
        {'　'}{item.has_header ? t('表头第 ' + (layout.skip + 1) + ' 行', 'Header on row ' + (layout.skip + 1)) : t('无表头','No header')}
        {layout.footer > 0 && t('，跳过末尾 ' + layout.footer + ' 行', ', skip ' + layout.footer + ' trailing rows')}</span>
      <span>{t('日期 ', 'Date ')}{column(c.booking_date)}{!result && '　' + item.date_example}</span>
      {c.description !== undefined && <span>{t('摘要 ', 'Description ')}{column(c.description)}</span>}
      {c.identity !== undefined && c.identity_check === undefined && <span>{t('账号 ', 'Account ')}{column(c.identity)} {review?.identity_hint}</span>}
      <span>{c.delta !== undefined ? t('金额 ', 'Amount ') + column(c.delta) +
        (layout.reverse ? (card ? t('，正数为消费', ', purchases are positive') : t('，正数为流出', ', positive means outflow'))
          : card ? t('，负数为消费', ', purchases are negative') : t('，正数为流入', ', positive means inflow'))
        : t('流出 ', 'Outflow ') + column(c.debit!) + t('，流入 ', ', inflow ') + column(c.credit!)}</span>
      {c.currency !== undefined && <span>{t('币种 ', 'Currency ')}{column(c.currency)}</span>}
      {c.identity_check !== undefined && <span>{t('账户标识 ', 'Account identifiers ')}{column(c.identity!)}、{column(c.identity_check)}</span>}
    </div>
    <div className="flex flex-wrap gap-2">
      {!target && <FilterSelect label={t('账户类型','Product')} placeholder={t('账户类型','Product')} value={product} disabled={locked}
        onChange={change(setProduct)} items={[{value:'deposit', label:t('存款账户','Deposit account')},{value:'credit_card', label:t('信用卡','Credit card')}]}/>}
      {!target && item.needs_currency && <Input className="w-36" size="compact" value={currency} autoComplete="off" maxLength={3}
        aria-label={t('币种代码','Currency code')} placeholder={t('三位币种代码','Currency code')} disabled={locked}
        onChange={e => change(setCurrency)(e.target.value.toUpperCase())}/>}
      <FilterSelect label={t('编码','Encoding')} placeholder="" value={encoding} disabled={locked} onChange={change(setEncoding)}
        items={[{value:'utf-8-sig',label:'UTF-8'},{value:'cp1252',label:'Windows-1252'}]}/>
      <FilterSelect label={t('小数点','Decimal mark')} placeholder="" value={decimal} disabled={locked} onChange={change(setDecimal)}
        items={[{value:'.',label:t('小数点 1.25','Decimal 1.25')},{value:',',label:t('小数点 1,25','Decimal 1,25')}]}/>
    </div>
    {conditional && <label className="flex items-start gap-2">
      <input type="checkbox" checked={confirmed} disabled={locked} onChange={e => { reset(); confirm(e.target.checked) }}/>
      <span>{[
        c.identity_check !== undefined && t('两列均为本方账号','Both identifiers belong to my account'),
        item.assumptions.includes('currency_name_unverified') && t('币种为三位大写字母','Currency codes use three uppercase letters')
      ].filter(Boolean).join(t('，', '. '))}</span>
    </label>}
    <label className="grid gap-1">{!file && t('CSV 文件，单账户、单币种，最大 4 MB','CSV from one account in one currency, up to 4 MB')}
      <Input type="file" aria-label={t('CSV 账单', 'CSV statement')} accept=".csv,text/csv" disabled={locked} onChange={e => { reset(); setFile(e.target.files?.[0]) }}/>
    </label>
    {!result && <div><Button type="button" disabled={locked || !ready} onClick={preview}>
      {busy ? t('读取中…','Reading…') : t('预览','Preview')}</Button></div>}
    {error && <p className="m-0 text-neg" role="alert">{error}</p>}
    {result && <section role="status" className="grid gap-2">
      <strong>{result.observed.start}{result.observed.end !== result.observed.start && ' — ' + result.observed.end}　{result.count} {t('笔',result.count === 1 ? 'entry' : 'entries')}</strong>
      <span className="wrap-anywhere">{result.currency}　{card ? t('还款及退款 ', 'Repayments and refunds ') : t('流入 ', 'Inflow ')}{formatSourceAmount(result.inflow,result.currency)}　{card ? t('消费及费用 ', 'Purchases and fees ') : t('流出 ', 'Outflow ')}{formatSourceAmount(result.outflow,result.currency)}</span>
      {!!outside && <span>{t('已排除其他月份 ' + outside + ' 笔', 'Outside this month: ' + outside)}</span>}
      <ImportRows rows={result.sample} count={result.count} currency={result.currency}/>
      {review && target && <div className="flex flex-wrap items-center justify-end gap-2">
        {review.replace_version && <span className="text-warn">{t('将替换本月原件', 'Replaces this month’s statement')}</span>}
        <Button type="button" variant={review.replace_version ? 'danger' : 'default'} disabled={locked}
          onClick={() => void save()}>{review.replace_version ? t('确认替换','Confirm replacement') : t('确认导入','Confirm import')}</Button>
      </div>}
    </section>}
    {source && <details className="wrap-anywhere text-sm text-ink-2">
      <summary>{item.source}　{source.license}</summary>
      <p>{source.repository}　{source.commit}　{source.path}　{item.locator}</p>
      <p>{source.changes}</p>
      <p className="whitespace-pre-wrap">{source.notice}</p>
    </details>}
  </div>
}
