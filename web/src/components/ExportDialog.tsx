import { useI18n } from "../i18n"
import { reportLanguage, reportTableTitle } from '../lib/reportLanguage'
import { archiveVersionLabel } from '../lib/archivePresentation'























import { useEffect, useState } from 'react'

import { reportsApi, exportReportsDownload } from '../api/reports'
import { ApiError } from '../api/errors'
import type {
  ExportDownloaded, ExportInput, ExportSaved, ExportTable,
} from '../api/types'
import { pickSavePath } from '../lib/desktop'
import { enterSubmits, formErrorAttrs, useScrollToFirstError } from '../lib/form'
import { toastUnexpectedFailure } from '../lib/toast'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import {
  Dialog, DialogContent, DialogFooter, DialogHeader,
  DialogTitle,
} from './ui/dialog'
import { Input } from './ui/input'




const TABLE_ORDER: ExportTable[] = ['bs', 'is', 'cf', 'equity', 'balances', 'rates', 'journal', 'registers']

interface Err {
  status: number
  detail: string
  field?: string
  options?: string[]
  currencies?: string[]
  accounts?: string[]
}

function errOf(e: ApiError): Err {
  const b = (e.body ?? {}) as { field?: string; options?: string[]; currencies?: string[]; accounts?: string[] }
  return { status: e.status, detail: e.detail, field: b.field,
           options: b.options, currencies: b.currencies, accounts: b.accounts }
}




function FieldError({ text }: { text: string }) {
  return (
    <p {...formErrorAttrs}
       className="mt-1.5 mb-0 animate-in fade-in-0 duration-quick text-min text-neg">
      {text}
    </p>
  )
}

type ExportView = Pick<ExportInput, 'layout' | 'basis' | 'asof'>
export function ExportButton({ mode, month, from, to, disabled, view, initialTables }: {
  mode: 'month' | 'range'
  month: string
  from: string
  to: string
   
  disabled?: boolean
  view?: ExportView
  initialTables?: ExportTable[]
}) {
  const { t: uiText } = useI18n()
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button type="button" size="compact" variant="secondary" className="text-ink-2" disabled={disabled}
              onClick={() => setOpen(true)}>
        {uiText("导出", "Export")}
      </Button>
      {open && (
        <ExportDialog open={open} onOpenChange={setOpen}
                      mode={mode} month={month} from={from} to={to} view={view} initialTables={initialTables} />
      )}
    </>
  )
}

function ExportDialog({ open, onOpenChange, mode, month, from, to, view, initialTables }: {
  open: boolean
  onOpenChange: (v: boolean) => void
  mode: 'month' | 'range'
  month: string
  from: string
  to: string
  view?: ExportView
  initialTables?: ExportTable[]
}) {
  const { t: uiText, locale } = useI18n()
   
  const [tables, setTables] = useState<ExportTable[]>(initialTables ?? TABLE_ORDER)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<Err | null>(null)
  

  const [manual, setManual] = useState(false)
  const [path, setPath] = useState('')
  const [saved, setSaved] = useState<ExportSaved | null>(null)
  const [got, setGot] = useState<ExportDownloaded | null>(null)

  const span = mode === 'range' ? uiText(`${from}至${to}`, `${from}_to_${to}`) : month
  const suggested = uiText(`incake报表_${span}.xlsx`, `incake_reports_${span}.xlsx`)
  const period: ExportInput = {
    ...view, tables, ...reportLanguage(locale),
    ...(mode === 'range' ? { range: { from, to } } : { month }),
  }

   
   
  useEffect(() => { setSaved(null); setGot(null); setErr(null) },
            [mode, month, from, to, tables, view?.layout, view?.basis, view?.asof, locale])

  const toggle = (t: ExportTable) => {
    setTables((old) => (old.includes(t)
      ? old.filter((x) => x !== t)
      : TABLE_ORDER.filter((x) => x === t || old.includes(x))))
  }

  

  const run = (fn: () => Promise<unknown>) => {
    setBusy(true)
    setErr(null)
    setSaved(null)
    setGot(null)
    fn()
      .catch((e: unknown) => {
        if (e instanceof ApiError) {
          setErr(errOf(e))
           
           
          toastUnexpectedFailure(e, uiText('没导出成', 'Export failed'))
        } else {
          setErr({ status: 0, detail: uiText('暂时无法导出，请重试。', 'Export unavailable. Try again.') })
        }
      })
      .finally(() => setBusy(false))
  }

   
  const saveTo = (target: string) => run(() =>
    reportsApi.exportReports({ ...period, save_to: target })
      .then((r) => { setSaved(r); setGot(null) }))

   
  const pickAndSave = async () => {
    setBusy(true)
    const r = await pickSavePath(suggested)
    if (r.ok) { saveTo(r.path); return }
    setBusy(false)
    if (r.reason === 'cancelled') return           
    setSaved(null)
    setGot(null)
    if (r.reason === 'unavailable') { setManual(true); return }
    setErr({ status: 0, detail: uiText('暂时无法打开另存为，请重试。', 'Could not open Save As. Try again.') })
  }

  const download = () => run(() =>
    exportReportsDownload(period).then((r) => { setGot(r); setSaved(null) }))

  const fieldErr = (f: string) =>
    (err && err.field === f ? err.detail : null)
  const pathError = fieldErr('save_to')
   
  const inlineFields = ['month', 'range', 'tables', 'save_to', 'layout', 'basis', 'asof']
  const topErr = err && (!err.field || !inlineFields.includes(err.field)) ? err.detail : null

   
   
  const body = useScrollToFirstError(err)

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!busy) onOpenChange(v) }}>
      <DialogContent aria-describedby={undefined} className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{uiText("导出报表", "Export reports")}</DialogTitle>
        </DialogHeader>

        {
}
        <form {...enterSubmits(() => saveTo(path.trim()),
                               !manual || busy || !path.trim() || tables.length === 0)}
              className="contents">

        <div ref={body} className="flex min-h-0 flex-col gap-4 overflow-y-auto scrollbar-thin pr-1">
          <div>
            <div className="text-min text-ink-3">{uiText("期间", "Period")}</div>
            <div className="mt-0.5 text-sm text-ink tnum">
              {mode === 'range' ? <><time dateTime={from}>{from}</time> {uiText('至', 'to')} <time dateTime={to}>{to}</time></> : <time dateTime={month}>{month}</time>}
            </div>
            {view?.basis && <div className="mt-1 text-min text-ink-2">
              {view.basis === 'as_issued' ? archiveVersionLabel(view.asof, uiText) : view.basis === 'period_defaults' ? uiText("逐月发行口径", "Reporting basis by month") : uiText("现行口径", "Current basis")}
            </div>}
            {fieldErr('month') && <FieldError text={fieldErr('month')!} />}
            {fieldErr('range') && <FieldError text={fieldErr('range')!} />}
            {['layout', 'basis', 'asof'].map(field => fieldErr(field) ? <FieldError key={field} text={fieldErr(field)!} /> : null)}
          </div>

          <div>
            <div className="text-min text-ink-3">{uiText("导出哪几张表", "Select reports")}</div>
            <div className="mt-1.5 flex flex-col gap-1.5">
              {TABLE_ORDER.map((t) => (
                <label key={t}
                       className="flex min-w-0 cursor-pointer items-start gap-2 text-sm text-ink">
                  <Checkbox checked={tables.includes(t)} disabled={busy}
                            onCheckedChange={() => toggle(t)} />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    {reportTableTitle(t, uiText)}
                    {t === 'registers' && <span className="ml-1 text-min text-ink-3">
                      {uiText('（台账与附注整簿）', '(including disclosures)')}
                    </span>}
                  </span>
                </label>
              ))}
            </div>
            {fieldErr('tables') && (
              <>
                <FieldError text={fieldErr('tables')!} />
                {err?.options && (
                  <p className="mt-0.5 mb-0 text-min text-ink-3">
                    {uiText("可选：", "Optional")}{err.options.map(o => reportTableTitle(o, uiText)).join(uiText('、', ', '))}
                  </p>
                )}
              </>
            )}
          </div>

          {manual && (
            <div>
              <div className="text-min text-ink-3">{uiText("保存位置", "Save location")}</div>
              <Input className="mt-1.5 tnum" value={path} disabled={busy}
                     placeholder={uiText("输入完整保存路径", "Enter the full destination path")}
                     aria-invalid={!!pathError || undefined}
                     onChange={(e) => setPath(e.target.value)} />
              <p className="mt-1 mb-0 text-min text-ink-3">
                {uiText("浏览器无法选位置：填完整路径，或直接下载。", "Enter a full path or download the file directly.")}
              </p>
              {pathError && <FieldError text={pathError} />}
            </div>
          )}
          {!manual && pathError && (
            <div role="alert">
              <div className="text-min text-ink-3">{uiText("保存位置", "Save location")}</div>
              <FieldError text={pathError} />
            </div>
          )}

          {topErr && (
            <div className="rounded-input bg-neg-bg px-3.5 py-2.5 text-sm text-neg">
              {topErr}
            </div>
          )}

          {saved && <SavedReceipt r={saved} />}
          {Boolean(err?.currencies?.length) && <p className="text-min text-neg [overflow-wrap:anywhere]">{uiText("币种：", "Currency: ")}{err!.currencies!.join('、')}</p>}
          {Boolean(err?.accounts?.length) && <p className="text-min text-neg [overflow-wrap:anywhere]">{uiText("科目：", "Account: ")}{err!.accounts!.join('、')}</p>}
          {got && (
            <div className="rounded-input bg-pos-bg px-3.5 py-2.5 text-sm text-pos [overflow-wrap:anywhere]">
              {uiText(`已下载 ${got.filename}（${got.sheets} 张工作表）`, `Downloaded ${got.filename} (${got.sheets} worksheets)`)}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button type="button" variant="secondary" disabled={busy}
                  onClick={() => onOpenChange(false)}>
            {saved || got ? uiText("完成", "Done") : uiText("取消", "Cancel")}
          </Button>
          {


}
          {manual ? (
            <>
              <Button type="button" variant="outline" disabled={tables.length === 0}
                      loading={busy} onClick={download}>
                {uiText("直接下载", "Download")}
              </Button>
              <Button type="submit" disabled={!path.trim() || tables.length === 0}
                      loading={busy}>
                {uiText("保存到这个位置", "Save here")}
              </Button>
            </>
          ) : (
            <Button type="button" disabled={tables.length === 0} loading={busy}
                    onClick={pickAndSave}>
              {pathError && err?.status === 400 ? uiText("重新选择保存位置", "Choose another save location")
                : uiText("选择位置并导出", "Choose location and export")}
            </Button>
          )}
        </DialogFooter>

        </form>
      </DialogContent>
    </Dialog>
  )
}

 
function SavedReceipt({ r }: { r: ExportSaved }) {
  const { t: uiText } = useI18n()
  return (
    <div className="rounded-input bg-pos-bg px-3.5 py-2.5 text-sm text-pos [overflow-wrap:anywhere]">
      <div>{uiText("已保存到", "Saved to")} {r.path}</div>
      <div className="mt-1 text-min">
        {uiText("已导出", "Exported")} {r.months.length} {uiText("个月，共", "months,")} {r.sheets.length} {uiText("张工作表。", "worksheets.")}
      </div>
      <ul className="m-0 mt-1 list-none p-0 text-min">
        {r.sources.map((s) => (
          <li key={s.month} className="flex flex-wrap gap-x-3 gap-y-1">
            <time dateTime={s.month} className="tnum">{s.month}</time>
            <span>{s.as_issued ? archiveVersionLabel(s.as_issued, uiText) : uiText("实时", "Live")}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
