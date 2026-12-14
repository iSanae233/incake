import { useI18n } from "../i18n"
import { useEffect, useRef, useState } from 'react'
import { queueApi } from '../api/queue'
import { ApiError, publicErrorMessage } from '../api/errors'
import type { PartyLiabilityCreated } from '../api/types'
import { enterSubmits } from '../lib/form'
import { Field } from './Field'
import { TransactionForm } from './TransactionForm'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Input } from './ui/input'

export function NewPartyLiabilityDialog({ onClose, isCurrent, onCreated }: {
  onClose: () => void
  isCurrent: () => boolean
  onCreated: (result: PartyLiabilityCreated) => Promise<string>
}) {
  const { t: uiText } = useI18n()
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<{ detail: string; field?: string; status?: number } | null>(null)
  const [result, setResult] = useState<PartyLiabilityCreated | null>(null)
  const [feedback, setFeedback] = useState('')
  const mounted = useRef(true)
  const inFlight = useRef(false)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const current = () => mounted.current && isCurrent()
  const submit = async () => {
    if (inFlight.current || !name.trim() || result) return
    inFlight.current = true
    setBusy(true); setError(null)
    try {
      const created = await queueApi.createPartyLiability({ name: name.trim(), ...(note.trim() ? { note: note.trim() } : {}) })
      if (!current()) return
      setResult(created)
      if (created.created && created.mode === 'written') {
        const message = await onCreated(created)
        if (current()) setFeedback(message)
      }
    } catch (e) {
      if (current()) {
        const ae = e instanceof ApiError ? e : null
        setError({ detail: publicErrorMessage(e, '暂时无法新建借款账户，请重试。'),
          field: (ae?.body as { field?: string } | undefined)?.field, status: ae?.status })
      }
    } finally {
      inFlight.current = false
      if (current()) setBusy(false)
    }
  }
  return <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose() }}>
    <DialogContent className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-md">
      <DialogHeader><DialogTitle>{uiText("新建借款账户", "New loan account")}</DialogTitle>
        <DialogDescription>{uiText("填写中文名称和说明，创建后仍需选择账户并保存本笔借入决定。", "Enter a Chinese name and description. Then select the account and save the loan details.")}</DialogDescription>
      </DialogHeader>
      <form className="contents" {...enterSubmits(() => { void submit() }, busy || !name.trim() || Boolean(result))}><TransactionForm className="min-h-0 overflow-y-auto scrollbar-thin" data-transaction-form-body>
        {error && (!error.field || !['name', 'note'].includes(error.field) || error.status === 409)
          && <Banner tone={error.status === 409 ? 'warn' : 'bad'}>{error.detail}</Banner>}
        {result ? result.created && result.mode === 'written'
          ? <p role="status">{feedback || uiText("账户已创建，正在刷新可用候选…", "Account created. Refreshing options…")}</p>
          : <><Banner tone="warn">{uiText("账户尚未写入，不能选择。请保留以下登记片段。", "Account not saved. Keep the registration text below.")}</Banner>
            <pre className="max-w-full overflow-x-auto text-tiny">{result.snippet ?? ''}</pre></>
          : <>
            <Field label={uiText("中文名称", "Chinese name")} error={error?.field === 'name' && error.status !== 409 ? error.detail : undefined}>
              <Input value={name} disabled={busy} onChange={(e) => { setName(e.target.value); setError(null) }} />
            </Field>
            <Field label={uiText("账户说明", "Account description")} hint={uiText("可不填", "Optional")} error={error?.field === 'note' && error.status !== 409 ? error.detail : undefined}>
              <Input value={note} disabled={busy} onChange={(e) => { setNote(e.target.value); setError(null) }} />
            </Field>
          </>}
        </TransactionForm><DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{result ? uiText("返回借入决定", "Back to loan details") : uiText("取消", "Cancel")}</Button>
          {!result && <Button type="submit" disabled={!name.trim() || busy} loading={busy}>{uiText("创建借款账户", "Create loan account")}</Button>}
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}
