import { useEffect, useRef, useState } from 'react'

import { monthApi } from '../../api/months'
import { readContext } from '../../api/readCache'
import { StatementSummaryView } from '../StatementSummaryView'
import { StatementPreviewPanel, type PreviewSelection } from './StatementPreview'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { useI18n, type Message } from '../../i18n'
import { UploadDetailsButton, UploadGuide } from './UploadDetails'
import { uploadGuide, uploadReadState } from './uploadLanguage'
import type { IdentifyFile, UnknownFile, UploadChannelRow, UploadOriginal } from '../../api/types'
import { ConfirmReplacement, RemoveOriginal, type Replacement } from './OriginalActions'

import { ChannelLogo } from '../ChannelLogo'

import { Collapse, CollapseChevron } from '../Collapse'

import { Button } from '../ui/button'
import { scrollElementIntoView } from '../../lib/scroll'

import { UNDER, acceptsFile, fileFormats, bytes, when, unreadable, type Pickers } from './uploadModel'
function successText(name: string, replaced: boolean, hadFile: boolean): Message {
  if (replaced) return [`已替换 ${name}（内容不同）`, `Replaced ${name} with updated content`]
  if (hadFile) return [`已有相同内容，未变动（仍是 ${name}）`, `Already received the same file as ${name}`]
  return [`已存为 ${name}`, `Saved as ${name}`]
}

 
export function ChannelRow({ month, ch, ident, pickers, onChanged }: {
  month: string
  ch: UploadChannelRow
  ident: IdentifyFile | null
   
  pickers: Pickers
   
  onChanged: (changed: boolean) => void
}) {
  const { t, locale } = useI18n()
  const input = useRef<HTMLInputElement>(null)
  const rowEl = useRef<HTMLDivElement>(null)
  const original = ch.file ?? ch.existing_file ?? null
  const fileName = original?.name
  const [selection, setSelection] = useState<PreviewSelection | null>(null)
  const previewId = useRef(0)
  const [context] = useState(readContext)
  useEffect(() => {
    if (!fileName) return
     
     
    pickers.set(fileName, () => {
      scrollElementIntoView(rowEl.current, { block: 'center' })
      setDetail(true)
      input.current?.click()
    })
    return () => { pickers.delete(fileName) }
  }, [fileName, pickers])
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)
   
  const [pending, setPending] = useState<Replacement | null>(null)
  const [msg, setMsg] = useState<Message | null>(null)
  const [fail, setFail] = useState<{ detail: string; field?: string; busy?: boolean; options?: { account_id: string; label: string }[] } | null>(null)
  const [detail, setDetail] = useState(false)

  const send = (file: File, replacement?: UploadOriginal) => {
    const original = replacement ?? ch.file
    const hadFile = ch.uploaded === true    
    setBusy(true); setFail(null); setMsg(null)
     
    monthApi.putUpload(month, ch.id, file, !!replacement, ch.slot ?? undefined, ch.account_id ?? undefined, original?.version)
      .then((r) => {
        setPending(null)
        setMsg(successText(r.name, r.replaced, hadFile))
         
         
        onChanged(!r.unchanged || !hadFile)
      })
      .catch((failure: unknown) => {
        const error = failure instanceof ApiError ? failure : null
        const body = (error?.body ?? {}) as { reason?: string; field?: string; options?: { account_id: string; label: string }[] }
        if (!replacement && error?.status === 409 && body.reason === 'exists') {
          setDetail(true)
          setPending({ file, original })
        } else {
          setPending(null)
          setFail({ detail: publicErrorMessage(failure, t('上传未完成，请重试。', 'Upload failed. Try again.')), field: body.field, options: body.options })
        }
      })
      .finally(() => setBusy(false))
  }

  const pick = (file: File | null | undefined) => {
    if (!file || busy || context !== readContext()) return
    if ((ch.community_csv || ch.upload?.strict_ext) && !acceptsFile(file.name, ch.ext)) {
      setSelection(null)
      setPending(null)
      setMsg(null)
      setFail({ detail: t(`请选择 ${ch.name} 的 ${fileFormats(ch.ext)} 账单。`, `Select a ${fileFormats(ch.ext)} statement for ${ch.name}.`) })
      return
    }
    if (!ch.community_csv) return send(file)
    setMsg(null)
    if (!ch.account_id) {
      setFail({ detail: t('请先关联账单账户。', 'Link the account before previewing this statement.') })
      return
    }
    setFail(null)
    setDetail(false)
    setSelection({
      sequence: ++previewId.current, file, original, context,
      request: monthApi.previewStatement(month, ch.id, ch.account_id, file),
    })
  }

  const del = ({ name, version }: UploadOriginal) => {
    setBusy(true); setFail(null); setMsg(null)
    monthApi.deleteUpload(month, name, version)
      .then(() => { setMsg([`已删除 ${name}`, `Removed ${name}`]); onChanged(true) })
      .catch((failure: unknown) => {
        const error = failure instanceof ApiError ? failure : null
        setFail({ detail: publicErrorMessage(failure, t('删除未完成，请重试。', 'Removal failed. Try again.')), busy: error?.status === 409 })
      })
      .finally(() => setBusy(false))
  }

  return (
    <div>
      <div data-upload-row ref={rowEl}
           className={`flex min-h-14 min-w-0 items-start gap-3 rounded-input px-1 py-2.5 ${over ? 'bg-bg-neutral ring-2 ring-inset ring-bright' : ''}`}
           onDragOver={event => { event.preventDefault(); if (!busy) setOver(true) }}
           onDragLeave={event => {
             if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false)
           }}
           onDrop={event => {
             event.preventDefault()
             setOver(false)
             if (!selection) pick(event.dataTransfer.files[0])
           }}>
        <input ref={input} type="file" hidden disabled={busy || !!selection} accept={ch.ext.join(',')}
               onChange={event => { pick(event.target.files?.[0]); event.target.value = '' }} />
        <span aria-hidden="true" className="mt-0.5 shrink-0"><ChannelLogo id={ch.id} label={ch.name} size={30} /></span>
        <div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-5 gap-y-2">
          <div className="min-w-0 basis-full space-y-1 sm:basis-64">
            <div data-upload-name className="text-body font-bold text-ink [overflow-wrap:anywhere]">{ch.name}</div>
            <div className="text-min text-ink-3 [overflow-wrap:anywhere]">
              {ch.community_csv && ch.source ? uploadGuide(ch, t) : original?.name ?? t('账单文件', 'Statement file') + ' ' + fileFormats(ch.ext)}
            </div>
          </div>
          <div data-upload-actions className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
            {busy && <span className="text-min text-ink-3" role="status">{t('处理中…', 'Working…')}</span>}
            {ident && <span className={`text-min ${unreadable(ident) ? 'text-neg' : 'text-forest'}`}>{uploadReadState(ident.reason.code, t)}</span>}
            {!ch.uploaded && !selection && <Button type="button" size="sm" variant="outline" data-upload-new
              disabled={busy} onClick={() => input.current?.click()}>{original ? t('替换', 'Replace') : t('选择文件', 'Choose file')}</Button>}
            {!selection && (original || (!ch.community_csv && ch.source) || ch.upload?.hint) && <UploadDetailsButton open={detail} files={Boolean(original)} toggle={() => setDetail(open => !open)} />}
          </div>
        </div>
      </div>
      {selection ? <div className={UNDER}>
        <StatementPreviewPanel key={selection.sequence} month={month} channel={ch} selection={selection} current={original}
          onCancel={() => setSelection(null)} onRetry={() => pick(selection.file)} onStale={() => onChanged(false)}
          onSaved={result => {
            setSelection(null)
            setMsg(successText(result.name, result.replaced, !!original))
            onChanged(!result.unchanged || !original)
          }} />
      </div> : ch.community_csv && ch.statement_error
        ? <p className={UNDER + ' text-min text-neg [overflow-wrap:anywhere]'} role="alert">
          {t(ch.statement_error, 'The original could not be verified. Choose a replacement statement.')}
        </p>
        : ch.statement_summary && <div className={UNDER}><StatementSummaryView statement={ch.statement_summary} /></div>}
      <Collapse open={detail && !selection} className="ml-10">
        <div className="space-y-2 py-2">
          {original ? <>
            <p className="m-0 flex flex-wrap gap-x-4 gap-y-1 text-min text-ink-3">
              {ch.community_csv && <bdi className="[overflow-wrap:anywhere]">{original.name}</bdi>}
              <span>{bytes(original.size, locale)}</span><span>{t('收到于', 'Received')} {when(original.mtime, locale)}</span>
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {ch.uploaded && <Button type="button" size="sm" variant="outline" disabled={busy}
                onClick={() => input.current?.click()}>{t('替换', 'Replace')}</Button>}
              {!pending && <RemoveOriginal month={month} file={original} disabled={busy} onConfirm={del} />}
            </div>
          </> : <UploadGuide row={ch} />}
        </div>
      </Collapse>
      {(pending || msg || fail) && <div className={UNDER}>
        {pending && <ConfirmReplacement month={month} pending={pending} current={ch.file} busy={busy}
          onCancel={() => setPending(null)} onConfirm={send} />}
        {msg && <p role="status" className="m-0 text-min text-pos [overflow-wrap:anywhere]">{t(...msg)}</p>}
        {fail && <>
          <p role="alert" className={`m-0 text-min [overflow-wrap:anywhere] ${fail.busy ? 'text-warn' : 'text-neg'}`}>
            {fail.detail}
          </p>
          {fail.options?.length ? <p className="m-0 mt-1 text-min text-ink-3">{t('可选账户：', 'Available accounts: ')}{fail.options.map(option => option.label).join(t('、', ', '))}</p> : null}
        </>}
      </div>}
    </div>
  )
}







export function UnknownFileRow({ month, u, onChanged }: {
  month: string; u: UnknownFile
   
  onChanged: (changed: boolean) => void
}) {
  const { t, locale } = useI18n()
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<string | null>(null)
  const [detail, setDetail] = useState(false)

  return (
    <div className="min-w-0 space-y-2 py-2">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="min-w-0 text-sm text-ink [overflow-wrap:anywhere]">{u.name}</span>
        <span className="text-min text-neg">{u.reason}</span>
        <button type="button" aria-expanded={detail}
          className="ml-auto flex min-h-8 items-center gap-1 rounded-input px-1 text-min text-ink-2 cursor-pointer focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
          onClick={() => setDetail(open => !open)}>
          <CollapseChevron open={detail} className="size-3.5" /> {t('资料详情', 'File details')}
        </button>
      </div>
      <Collapse open={detail}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-min text-ink-3">
          <span>{bytes(u.size, locale)}</span><span>{t('收到于', 'Received')} {when(u.mtime, locale)}</span>
          <RemoveOriginal month={month} file={u} disabled={busy} onConfirm={({ name, version }) => {
            setBusy(true)
            setFail(null)
            monthApi.deleteUpload(month, name, version)
              .then(() => onChanged(true))
              .catch(failure => setFail(publicErrorMessage(failure, t('删除未完成，请重试。', 'Removal failed. Try again.'))))
              .finally(() => setBusy(false))
          }} />
        </div>
      </Collapse>
      {fail && <p role="alert" className="m-0 text-min text-neg [overflow-wrap:anywhere]">{fail}</p>}
    </div>
  )
}
