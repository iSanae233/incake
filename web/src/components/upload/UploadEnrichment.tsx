import { useEffect, useId, useRef, useState } from 'react'

import { monthApi } from '../../api/months'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { useI18n, type Message } from '../../i18n'
import type { EnrichmentRow, UploadOriginal } from '../../api/types'
import { ConfirmReplacement, RemoveOriginal, type Replacement } from './OriginalActions'

import { ChannelLogo } from '../ChannelLogo'

import { Collapse, CollapseChevron } from '../Collapse'
import { Button } from '../ui/button'
import { scrollElementIntoView } from '../../lib/scroll'

import { ROW, UNDER, acceptsFile, fileFormats, type Pickers } from './uploadModel'
import { UploadDetailsButton, UploadGuide } from './UploadDetails'
import { uploadName } from './uploadLanguage'

export function EnrichRow({ month, row, pickers, onChanged, statements }: {
  month: string
  row: EnrichmentRow
   
  pickers: Pickers
   
  onChanged: (changed: boolean) => void
  statements?: EnrichmentRow[]
}) {
  const { t } = useI18n()
  const countId = useId()
  const input = useRef<HTMLInputElement>(null)
  const rowEl = useRef<HTMLDivElement>(null)
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)
  const [statementFilesOpen, setStatementFilesOpen] = useState(false)
  const [notes, setNotes] = useState<Note[]>([])
  const [pending, setPending] = useState<Replacement | null>(null)
  const statement = row.upload?.placement === 'statement'
  const name = uploadName(row, t)
  const singleStatement = statement && row.files.length === 1 ? row.files[0] : null
  const names = row.files.map((f) => f.name).join('/')
  useEffect(() => {
    const open = () => {
      const disclosure = rowEl.current?.closest('details')
      if (disclosure) disclosure.open = true
      scrollElementIntoView(rowEl.current, { block: 'center' })
      input.current?.click()
    }
    const keys = names ? names.split('/') : []
    for (const k of keys) pickers.set(k, open)
    return () => { for (const k of keys) pickers.delete(k) }
  }, [names, pickers])

  

  const sendAll = async (files: File[], replacement?: UploadOriginal) => {
    if (!files.length || busy) return
    setBusy(true); setNotes([]); setPending(null)
    const out: Note[] = []
    const many = files.length > 1
     
    let changed = false
    let attempted = false
    for (const [i, file] of files.entries()) {
      const position = many ? i + 1 : undefined
      if (row.ext.length && !acceptsFile(file.name, row.ext)) {
        const alternatives = statements?.filter(other => other.enriches.some(id => row.enriches.includes(id))
          && acceptsFile(file.name, other.ext))
        const match = alternatives?.length === 1 ? alternatives[0] : null
        const target = match && uploadName(match, t)
        const formats = fileFormats(row.ext)
        out.push({ tone: 'bad', position, text: target
          ? [`请在「${target}」上传此文件。此处只接收 ${formats}。`, `Upload this file under ${target}. This section accepts ${formats} only.`]
          : [`请选择 ${formats} 文件。`, `Select a ${formats} file.`] })
        continue
      }
      attempted = true
       
      const original = replacement ?? (statement ? row.files.find(item => item.name === file.name)
        : !row.multi && row.files.length === 1 ? row.files[0] : null)
      try {
        const r = await monthApi.putUpload(month, row.id, file, !!replacement, undefined, undefined, original?.version)
        if (!r.unchanged) changed = true
        if (r.unchanged) {
          const text: Message = statement ? ['该结单已上传', 'Statement already uploaded']
            : [`这份传过了（仍是 ${r.name}）`, `Already uploaded as ${r.name}`]
          out.push({ tone: 'ok', position, text })
        }
      } catch (e) {
        if (!replacement && e instanceof ApiError && e.status === 409 && (e.body as { reason?: string } | null)?.reason === 'exists') {
          setPending({ file, original: original ?? null })
          if (i + 1 < files.length) out.push({ tone: 'warn', text: ['后续文件尚未上传，请另行选择。', 'Select the remaining files again to upload them.'] })
          break
        }
        const detail = publicErrorMessage(e, '')
        const text: Message = detail ? [detail, detail] : ['上传未完成，请重试。', 'Upload failed. Try again.']
        const locked = e instanceof ApiError && e.status === 409
        out.push({ tone: locked ? 'warn' : 'bad', position, text })
        if (locked) break
      }
    }
    setNotes(out)
    setBusy(false)
    if (attempted) onChanged(changed)
  }

  const del = ({ name, version }: UploadOriginal) => {
    setBusy(true); setNotes([])
    monthApi.deleteUpload(month, name, version)
      .then(() => { setNotes([{ tone: 'ok', text: [`已删除 ${name}`, `Removed ${name}`] }]); onChanged(true) })
      .catch(error => {
        const detail = publicErrorMessage(error, '')
        setNotes([{ tone: error instanceof ApiError && error.status === 409 ? 'warn' : 'bad',
          text: detail ? [detail, detail] : ['删除未完成，请重试。', 'Removal failed. Try again.'] }])
      })
      .finally(() => setBusy(false))
  }

  const count = busy ? t('处理中…', 'Working…') : row.files.length
    ? t(`已收到 ${row.files.length} 份`, `${row.files.length} received`)
    : t('未上传', 'No files')
  const mark = <span aria-hidden="true" className="shrink-0"><ChannelLogo id={row.upload?.icon || row.id} label={name} size={30}/></span>
  const files = row.files.map(file => (
    <div key={file.name} data-enrich-file className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 py-1">
      {!singleStatement && <span className="min-w-0 flex-1 text-sm [overflow-wrap:anywhere]">{file.name}</span>}
      <RemoveOriginal month={month} file={file} disabled={busy || !!pending} onConfirm={del} />
    </div>
  ))
  const confirmation = pending && <ConfirmReplacement month={month} pending={pending} busy={busy}
    current={row.files.find(item => item.name === pending.original?.name) ?? null}
    onCancel={() => setPending(null)} onConfirm={(file, original) => { void sendAll([file], original) }} />
  const notice = notes.map((note, i) => (
    <p key={i} role={note.tone === 'bad' ? 'alert' : 'status'}
      className={`mt-1.5 mb-0 text-min ${NOTE_TONE[note.tone]}`}>
      {note.position && t(`第 ${note.position} 份：`, `File ${note.position}: `)}{t(...note.text)}
    </p>
  ))
  const upload = <Button type="button" size="sm" variant="outline" data-upload-new disabled={busy}
    onClick={() => input.current?.click()}>
    {row.upload?.button ? t(row.upload.button, row.upload.button_en || row.upload.button) : t('添加资料', 'Add files')}
  </Button>
  const uploadRow = { 'data-upload-row': true, 'data-enrich-row': true, 'data-upload-channel': row.id, ref: rowEl }
  const drop = {
    onDragOver: (event: React.DragEvent) => { event.preventDefault(); setOver(true) },
    onDragLeave: () => setOver(false),
    onDrop: (event: React.DragEvent) => {
      event.preventDefault()
      setOver(false)
      const disclosure = rowEl.current?.closest('details')
      if (disclosure) disclosure.open = true
      void sendAll(Array.from(event.dataTransfer.files))
    },
  }
  const picker = <input ref={input} type="file" hidden multiple
    accept={row.ext.map(ext => ext.startsWith('.') ? ext : `.${ext}`).join(',')}
    onChange={event => {
      const picked = Array.from(event.target.files ?? [])
      event.target.value = ''
      void sendAll(picked)
    }}/>
  const dragStyle = over ? 'bg-bg-neutral ring-2 ring-inset ring-bright' : ''

  if (statement) return <>
    <div {...uploadRow} {...drop} className={`flex min-h-14 min-w-0 items-start gap-3 rounded-input px-1 py-2.5 ${dragStyle}`}>
      {picker}
      {mark}
      <div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-5 gap-y-2">
        <div className="min-w-0 basis-full space-y-1 sm:basis-64">
          <div data-upload-name className="text-body font-bold [overflow-wrap:anywhere]">{name}</div>
          <div className="text-min text-ink-3 [overflow-wrap:anywhere]">
            {singleStatement?.name ?? t('账单文件', 'Statement file') + ' ' + fileFormats(row.ext)}
          </div>
          {(busy || row.files.length > 0) && <div role="status" className="text-min text-ink-3">{count}</div>}
        </div>
        <div data-upload-actions className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
          {upload}
          {(row.files.length > 0 || row.source || row.upload?.hint) && <UploadDetailsButton open={statementFilesOpen} files={row.files.length > 0}
            toggle={() => setStatementFilesOpen(open => !open)} />}
        </div>
      </div>
    </div>
    <Collapse open={statementFilesOpen} className="ml-10">
      <div className="space-y-2 py-2"><UploadGuide row={row} />{files}</div>
    </Collapse>
    {(pending || notes.length > 0) && <div className={UNDER}>{confirmation}{notice}</div>}
  </>

  return <details {...drop} data-enrich-disclosure className="group/enrich">
    <summary aria-label={name} aria-describedby={countId} className={`${ROW} ${dragStyle} cursor-pointer [&::-webkit-details-marker]:hidden focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright`}>
      {mark}
      <span className="min-w-0 flex-1 text-body text-ink [overflow-wrap:anywhere]">{name}</span>
      <span id={countId} aria-live="polite" className="min-w-0 text-right text-min text-ink-3">{count}</span>
      <CollapseChevron open={false} className="size-4 group-open/enrich:rotate-90"/>
    </summary>
    <div {...uploadRow} className={`${UNDER} min-w-0`}>
      {picker}
      <div className="flex min-w-0 flex-wrap items-start gap-x-4 gap-y-2">
        <UploadGuide row={row} />
        {upload}
      </div>
      {files}
      {confirmation}
      {notice}
    </div>
  </details>
}

type Note = { text: Message; position?: number; tone: 'ok' | 'warn' | 'bad' }
const NOTE_TONE: Record<Note['tone'], string> = {
  ok: 'text-pos', warn: 'text-warn', bad: 'text-neg',
}
