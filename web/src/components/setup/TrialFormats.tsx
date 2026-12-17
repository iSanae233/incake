import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { directoryPath } from '../../api/statementFormats'
import { postForm, requestJson } from '../../api/transport'
import { useI18n } from '../../i18n'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { DialogHeader, DialogTitle } from '../ui/dialog'
import { Input } from '../ui/input'

type Trial = {
  format_id: string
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
    columns: { booking_date: number; currency?: number; identity?: number; identity_check?: number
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
  sample: {row: number; booking_date: string; account_delta: string}[]
}
const normalize = (s: string) => s.normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

export function TrialFormats({ initial, back, disabled }: {initial: string; back: () => void; disabled: boolean}) {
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
      <DialogTitle>{t('银行格式试读', 'Try bank formats')}</DialogTitle>
      <Button type="button" size="sm" variant="link" onClick={selected ? () => choose(undefined) : back}>
        {t('返回', 'Back')}</Button>
    </DialogHeader>
    {failed ? <p role="alert">{t('试读目录不可用，请检查应用安装。', 'Check the app installation.')}</p>
      : !catalog || !matches ? <p role="status">{t('正在读取…', 'Loading…')}</p>
      : selected ? <ReadTrial item={selected} catalog={catalog} disabled={disabled}/>
      : <>
        <Input type="search" value={term} onChange={e => search(e.target.value)} autoComplete="off"
          aria-label={t('搜索试读格式', 'Search trial formats')} placeholder={t('搜索银行、地区或来源', 'Bank, region or source')}/>
        <p role="status" className="m-0 text-sm text-ink-2">{t(
          '匹配 ' + matches.length + ' / ' + catalog.formats.length + ' 份格式。仅供试读，不会记账。',
          matches.length + ' of ' + catalog.formats.length + ' formats. Preview only. No entries will be posted.')}</p>
        <ul className="m-0 list-none overflow-y-auto p-0 max-h-[50dvh]">
          {matches.map(f => <li key={f.format_id}>
            <button type="button" disabled={disabled} className="grid w-full gap-1 rounded-input px-2 py-2 text-left text-table hover:bg-bg-neutral focus-visible:outline-forest"
              onClick={() => choose(f)}>
              <strong className="wrap-anywhere">{f.name}</strong>
              <span className="text-ink-2">{[f.source, f.date_example,
                f.has_header ? t('有表头', 'Header') : t('无表头', 'No header')].join('　')}</span>
            </button>
          </li>)}
        </ul>
      </>}
  </>
}

function ReadTrial({item, catalog, disabled}: {item: Trial; catalog: Directory; disabled: boolean}) {
  const { t } = useI18n()
  const [product, setProduct] = useState('')
  const [currency, setCurrency] = useState('')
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
  const ready = file && product && (!item.needs_currency || /^[A-Z]{3}$/.test(currency)) && (!conditional || confirmed)
  const locked = disabled || busy || !catalog.ready
  const reset = () => { show(undefined); warn('') }
  const change = (update: (s: string) => void) => (s: string) => { reset(); update(s) }
  const preview = async () => {
    if (locked || !file || !ready) return
    const form = new FormData()
    for (const [key, value] of Object.entries({product, encoding, decimal, digest: catalog.digest, format_id: item.format_id})) {
      form.set(key, value)
    }
    if (item.needs_currency) form.set('currency', currency)
    if (conditional) form.set('confirmed', 'yes')
    form.set('file', file)
    reset()
    setBusy(true)
    try {
      show(await postForm<Preview>(directoryPath + '/trial-preview', form, () => undefined))
    } catch (err) {
      warn(err instanceof ApiError && err.status > 0 && err.status < 500
        ? t(err.detail, 'Check the export layout, dates, amount signs and currency.')
        : t('试读失败，请检查文件和应用安装。', 'Check the file and app installation.'))
    } finally { setBusy(false) }
  }
  const column = (n: number) => t('第 ' + (n+1) + ' 列', 'column ' + (n+1))
  return <div className="grid min-w-0 gap-3 text-table">
    <strong className="wrap-anywhere">{item.name}</strong>
    {!catalog.ready && <p role="alert" className="m-0 text-warn">
      {t('受限解析服务不可用，目前只能查看格式。', 'The isolated reader is unavailable. You can still browse formats.')}</p>}
    <div className="grid gap-1 text-ink-2">
      <span>{layout.width} {t('列', 'columns')}　{delimiter === '\t' ? 'Tab' : delimiter === ';' ? t('分号','Semicolon') : t('逗号','Comma')}
        {'　'}{item.has_header ? t('表头在第 ' + (layout.skip + 1) + ' 行，列名待核对', 'Unverified header on row ' + (layout.skip + 1)) : t('无表头','No header')}
        {layout.footer > 0 && t('，跳过末尾 ' + layout.footer + ' 行', ', skip ' + layout.footer + ' trailing rows')}</span>
      <span>{t('日期 ', 'Date ')}{column(c.booking_date)}　{item.date_example}</span>
      <span>{c.delta !== undefined ? t('金额 ', 'Amount ') + column(c.delta) +
        (layout.reverse ? t('，正数为流出', ', positive means outflow') : t('，正数为流入', ', positive means inflow'))
        : t('流出 ', 'Outflow ') + column(c.debit!) + t('，流入 ', ', inflow ') + column(c.credit!)}</span>
      {c.currency !== undefined && <span>{t('币种 ', 'Currency ')}{column(c.currency)}</span>}
      {c.identity_check !== undefined && <span>{t('账户标识 ', 'Account identifiers ')}{column(c.identity!)}、{column(c.identity_check)}</span>}
    </div>
    <div className="flex flex-wrap gap-2">
      <FilterSelect label={t('账户类型','Product')} placeholder={t('账户类型','Product')} value={product} disabled={locked}
        onChange={change(setProduct)} items={[{value:'deposit', label:t('存款账户','Deposit account')},{value:'credit_card', label:t('信用卡','Credit card')}]}/>
      {item.needs_currency && <Input className="w-36" size="compact" value={currency} autoComplete="off" maxLength={3}
        aria-label={t('币种代码','Currency code')} placeholder={t('三位币种代码','Currency code')} disabled={locked}
        onChange={e => change(setCurrency)(e.target.value.toUpperCase())}/>}
      <FilterSelect label={t('编码','Encoding')} placeholder="" value={encoding} disabled={locked} onChange={change(setEncoding)}
        items={[{value:'utf-8-sig',label:'UTF-8'},{value:'cp1252',label:'Windows-1252'}]}/>
      <FilterSelect label={t('小数点','Decimal mark')} placeholder="" value={decimal} disabled={locked} onChange={change(setDecimal)}
        items={[{value:'.',label:t('小数点 1.25','Decimal 1.25')},{value:',',label:t('小数点 1,25','Decimal 1,25')}]}/>
    </div>
    {conditional && <label className="flex items-start gap-2">
      <input type="checkbox" checked={confirmed} disabled={locked} onChange={e => { reset(); confirm(e.target.checked) }}/>
      <span>{t('已核对', 'I verified ')}{[
        c.identity_check !== undefined && t('两列均为本方标识','both identifiers belong to my account'),
        item.assumptions.includes('currency_name_unverified') && t('币种列为三位大写代码','currency uses three uppercase letters')
      ].filter(Boolean).join(t('，',' and '))}</span>
    </label>}
    <label className="grid gap-1">{t('选择单一账户、单一币种的 CSV，最大 4 MB','CSV from one account in one currency, up to 4 MB')}
      <Input type="file" accept=".csv,text/csv" disabled={locked} onChange={e => { reset(); setFile(e.target.files?.[0]) }}/>
    </label>
    <div><Button type="button" disabled={locked || !ready} onClick={preview}>
      {busy ? t('读取中…','Reading…') : t('仅试读，不入账','Preview without posting')}</Button></div>
    {error && <p className="m-0 text-neg" role="alert">{error}</p>}
    {result && <section role="status" className="grid gap-2">
      <strong>{result.observed.start} — {result.observed.end}　{result.count} {t('笔','rows')}</strong>
      <span>{result.currency}　{t('流入 ', 'Inflow ')}{result.inflow}　{t('流出 ', 'Outflow ')}{result.outflow}</span>
      <table className="text-left tabular-nums">
        <caption>{t('请与原文件核对前 5 笔的日期和收支方向','Compare dates and signs for the first five entries')}</caption>
        <thead><tr><th>{t('记录','Record')}</th><th>{t('日期','Date')}</th><th>{t('金额','Amount')}</th></tr></thead>
        <tbody>{result.sample.map(r => <tr key={r.row}><td>{r.row}</td><td>{r.booking_date}</td><td>{r.account_delta}</td></tr>)}</tbody>
      </table>
    </section>}
    {source && <details className="wrap-anywhere text-sm text-ink-2">
      <summary>{item.source}　{source.license}</summary>
      <p>{source.repository}　{source.commit}　{source.path}　{item.locator}</p>
      <p>{source.changes}</p>
      <p className="whitespace-pre-wrap">{source.notice}</p>
    </details>}
  </div>
}
