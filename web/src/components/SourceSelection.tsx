import { useI18n } from "../i18n"
import { useEffect, useId, useRef, useState } from 'react'
import { monthApi } from '../api/months'
import { ApiError, publicErrorMessage } from '../api/errors'
import { readContext } from '../api/readCache'
import type { ExtractionOutcome, ExtractionScope, ExtractionSource, SourceDirectory } from '../api/sourceTypes'
import { Badge } from './ui/badge'
import { Button } from './ui/button'
import { Checkbox } from './ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Banner } from './layout/Banner'
import type { UploadRecoveries } from './upload/uploadModel'

const SOURCE_STATUS = { missing: '缺少资料', ready: '待识别', current: '已有结果', stale: '资料有变动' }
const SOURCE_OUTCOME = { success: '成功', failed: '失败', not_selected: '未选择' }
const RUN_OUTCOME = { complete: '所选来源识别成功', partial: '部分来源识别成功', failed: '所选来源识别失败', blocked: '识别结果未能发布' }

function sourceNote(source: ExtractionSource) {
  if (!source.selectable && source.disabled_reason) return source.disabled_reason
  if (source.kind === 'online' && !source.files.length && (source.status === 'ready' || source.status === 'missing')) return '选中后在线获取'
  return source.files.length ? source.files.join('、') : SOURCE_STATUS[source.status]
}

export function SourceSelection({ month, retryId, initialDirectory, onClose, onStart }: {
  month: string
  retryId?: string
  initialDirectory?: SourceDirectory | null
  onClose: () => void
  onStart: (scope: ExtractionScope) => Promise<void>
}) {
  const { t: uiText } = useI18n()
  const [directory, setDirectory] = useState<SourceDirectory | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [readError, setReadError] = useState<string | null>(null)
  const [unavailable, setUnavailable] = useState<string[]>([])
  const intent = useRef<Pick<ExtractionSource, 'id' | 'label'>[] | null>(null)
  const pending = useRef(false)
  const mounted = useRef(false)
  const loadSequence = useRef(0)
  const context = useRef(readContext()).current
  const baseId = useId()

  function acceptDirectory(next: SourceDirectory) {
    const prior = intent.current
    const wanted = prior?.map(source => source.id) ?? (retryId ? [retryId] : next.default_source_ids)
    const kept = next.sources.filter(source => source.selectable && wanted.includes(source.id)).map(source => source.id)
    setDirectory(next)
    setSelected(kept)
    setUnavailable(prior?.filter(source => !kept.includes(source.id)).map(source => source.label) ?? [])
  }

  async function load() {
    const sequence = ++loadSequence.current
    const current = () => mounted.current && sequence === loadSequence.current
    setLoading(true)
    setDirectory(null)
    setReadError(null)
    try {
      if (context !== readContext()) throw new ApiError(409, uiText('账本已切换，请关闭后重新打开。', 'Ledger changed. Close and reopen this dialog.'))
      const next = await monthApi.sources(month)
      if (!current() || context !== readContext()) return
      if (next?.month !== month) throw new ApiError(502, uiText('来源月份不符，请重试。', 'Sources did not match the selected month. Try again.'))
      acceptDirectory(next)
    } catch (e) {
      if (current()) setReadError(publicErrorMessage(e, uiText('来源读取失败，请重试。', 'Could not load sources. Try again.')))
    } finally {
      if (current()) setLoading(false)
    }
  }

  useEffect(() => {
    mounted.current = true
    if (initialDirectory?.month === month) {
      acceptDirectory(initialDirectory)
      setLoading(false)
    } else void load()
    return () => { mounted.current = false }
  }, [])

  async function submit() {
    if (directory?.month !== month || loading || pending.current || !selected.length) return
    if (context !== readContext()) { setError(uiText('账本已切换，请关闭后重新打开。', 'Ledger changed. Close and reopen this dialog.')); return }
    pending.current = true
    setBusy(true)
    setError(null)
    try {
      await onStart({ revision: directory.revision, source_ids: selected })
      if (mounted.current) onClose()
    } catch (e) {
      if (!mounted.current) return
      setError(publicErrorMessage(e, uiText('暂时无法开始识别，请重试。', 'Could not start processing. Try again.')))
      if (e instanceof ApiError && e.status === 409 && context === readContext()) {
         
        intent.current = directory.sources.filter(source => selected.includes(source.id))
        await load()
      }
    } finally {
      pending.current = false
      if (mounted.current) setBusy(false)
    }
  }

  const local = directory?.sources.filter((source) => source.kind !== 'online' || source.files.length) ?? []
  const online = directory?.sources.filter((source) => source.kind === 'online' && !source.files.length) ?? []
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !pending.current) onClose() }}>
      <DialogContent className="flex max-h-[90dvh] flex-col sm:max-w-lg" showCloseButton={!busy}>
        <DialogHeader className="shrink-0 pr-8">
          <DialogTitle className="m-0">{uiText("选择识别来源", "Select sources to process")}</DialogTitle>
          <DialogDescription className="m-0">{month}{uiText("，仅处理所选来源。", ". Only selected sources will be processed.")}</DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-1 scrollbar-thin">
          {error && <Banner tone="bad" role="alert">{error}</Banner>}
          {readError && <Banner tone="bad">{readError}</Banner>}
          {directory && unavailable.length > 0 && <Banner role="status" className="break-words">
            {uiText('以下所选来源已不可用：', 'Previously selected sources no longer available: ')}{unavailable.join(uiText('、', ', '))}
          </Banner>}
          {loading ? <p role="status" className="m-0 text-sm text-ink-3">{uiText("正在读取来源…", "Loading sources…")}</p>
            : !directory ? <Button variant="secondary" disabled={busy} onClick={() => { void load() }}>{uiText("重新读取来源", "Reload sources")}</Button>
            : directory.sources.length === 0 ? <p className="m-0 text-sm text-ink-3">{uiText("本月暂无可选来源。", "No sources available this month.")}</p>
            : [local, online].map((sources, group) => sources.length > 0 && (
              <fieldset key={group} className="m-0 min-w-0 border-0 p-0">
                <legend className="mb-2 px-0 text-sm font-bold">{group === 0 ? uiText("本地资料", "Local files") : uiText("在线来源", "Connected sources")}</legend>
                {sources.map((source, index) => {
                  const id = `${baseId}-${group}-${index}`
                  return (
                    <label key={source.id} className="flex items-start gap-3 rounded-input px-2 py-2 hover:bg-bg-neutral">
                      <Checkbox className="mt-0.5" aria-labelledby={id} aria-describedby={`${id}-detail`}
                                checked={selected.includes(source.id)} disabled={busy || !source.selectable}
                                onCheckedChange={(checked) => setSelected((ids) => checked ? [...ids, source.id] : ids.filter((i) => i !== source.id))} />
                      <span className="min-w-0 text-sm">
                        <span id={id} className="block break-words font-bold">{source.label}</span>
                        <span id={`${id}-detail`} className="block break-words text-min text-ink-3">{sourceNote(source)}</span>
                      </span>
                    </label>
                  )
                })}
              </fieldset>
            ))}
        </div>
        <DialogFooter className="shrink-0">
          <Button variant="secondary" disabled={busy} onClick={onClose}>{uiText("取消", "Cancel")}</Button>
          <Button loading={busy} disabled={loading || directory?.month !== month || selected.length === 0}
                  onClick={() => { void submit() }}>
            {uiText("开始识别", "Process files")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function SourceResults({ result, onRetry, recoveries, onCredentials }: {
  result: ExtractionOutcome
  onRetry?: (id: string) => void
  recoveries?: UploadRecoveries
  onCredentials?: () => void
}) {
  const { t: uiText } = useI18n()
  const outcome = result.extract_outcome
  if (!outcome) return null
  return (
    <section data-extraction-outcome={outcome} className="flex flex-col gap-2" aria-label={uiText("识别结果", "Processing results")}>
      <h2 className="m-0 text-body font-bold">{RUN_OUTCOME[outcome]}</h2>
      <ul className="m-0 list-none p-0">
        {result.source_results?.map(source => {
          const recovery = recoveries?.get(source.recovery_action ?? '')
          return <li key={source.source_id} data-source-outcome={source.outcome} className="flex flex-wrap items-start gap-x-4 gap-y-2 py-2">
            <div className="min-w-0 flex-1 basis-44">
              <div className="flex flex-wrap items-center gap-2 text-sm font-bold">
                <span className="break-words">{source.label}</span>
                <Badge variant={source.outcome === 'failed' ? 'warn' : source.outcome === 'success' && source.published ? 'ok' : 'mut'}>
                  {source.outcome === 'success' && !source.published ? uiText("识别成功，结果未发布", "Processed but not published") : SOURCE_OUTCOME[source.outcome]}
                </Badge>
              </div>
              {source.detail && <p className="m-0 break-words text-min text-ink-3">{source.detail}</p>}
              {source.retained_previous && <p className="m-0 text-min text-ink-3">{uiText("保留了上次的识别结果。", "Previous results retained.")}</p>}
            </div>
            {source.outcome === 'failed' && <div className="flex flex-wrap gap-2">
              {recovery && (
                <Button size="sm" variant="secondary" onClick={recovery.focus}>{recovery.label}</Button>
              )}
              {source.recovery_action === 'check_credentials' && onCredentials && <Button size="sm" variant="secondary" onClick={onCredentials}>{uiText("检查连接设置", "Check connection settings")}</Button>}
              {(source.recovery_action === 'retry' || recovery) && onRetry && <Button size="sm" variant="secondary" onClick={() => onRetry(source.source_id)}>{uiText("重试此来源", "Retry this source")}</Button>}
            </div>}
          </li>
        })}
      </ul>
    </section>
  )
}
