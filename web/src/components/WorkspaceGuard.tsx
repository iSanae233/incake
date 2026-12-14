import { useEffect, useRef, useState, type ReactNode } from 'react'
import { bindWorkspace, ledgerNotice, observeWorkspace, primaryWorkspace, resumeWorkspace, suspendWorkspace } from '../api/transport'
import { useI18n } from '../i18n'
import { Button } from './ui/button'
import { BASE } from '../router'
import { workspaceApi } from '../api/workspaces'

export function WorkspaceGuard({children}: {children: ReactNode}) {
  const { t } = useI18n()
  const [ready, setReady] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    let live = true
    const block = () => setBlocked(true)
    let pending = 0
    const verify = () => {
      const sequence = ++pending
      void bindWorkspace().then(ok => {
        if (!live || sequence !== pending) return
        if (ok) { setReady(true); setBlocked(false); setFailed(false) }
        else { suspendWorkspace(); block() }
      }).catch(() => { if (live && sequence === pending) { suspendWorkspace(); block() } })
    }
    const changed = (e: StorageEvent) => { if (e.key === ledgerNotice) verify() }
    const restored = (event: PageTransitionEvent) => { if (event.persisted) verify() }
    window.addEventListener('pageshow', restored)
    window.addEventListener(ledgerNotice, block)
    window.addEventListener('storage', changed)
    verify()
    return () => {
      live = false
      window.removeEventListener('pageshow', restored)
      window.removeEventListener(ledgerNotice, block)
      window.removeEventListener('storage', changed)
    }
  }, [])
  useEffect(() => {
    if (blocked) dialog.current?.showModal()
    else dialog.current?.close()
  }, [blocked])
  const recover = async (primary: boolean) => {
    setBusy(true)
    try {
      if (primary) {
        const id = primaryWorkspace()
        await workspaceApi.setWorkspace(id, 'none').catch(() => null)
        if (await observeWorkspace() !== id) { setFailed(true); return }
        window.location.replace(BASE)
        return
      }
      const ok = await resumeWorkspace()
      setFailed(!ok)
      if (ok) { setBlocked(false); setReady(true) }
    } catch { setFailed(true) }
    finally { setBusy(false) }
  }
  return <>
    {ready && children}
    <dialog ref={dialog} aria-labelledby="workspace-state" onCancel={event => event.preventDefault()}
      className="m-auto max-w-sm rounded-input bg-bg p-6 text-ink backdrop:bg-black/30">
      <h2 id="workspace-state" className="m-0 text-body font-bold">
        {ready && !failed ? t('账本已切换，当前输入已保留','Ledger changed. Your draft is still here.')
          : t('暂时无法打开原账本','Original ledger unavailable')}
      </h2>
      <div className="mt-5 flex flex-wrap gap-3">
        <Button disabled={busy} onClick={() => void recover(false)}>
          {ready ? t('切回原账本','Return to original ledger') : t('重试','Retry')}
        </Button>
        {(ready || primaryWorkspace()) && <Button variant="outline" disabled={busy} onClick={() => ready ? window.location.replace(BASE) : void recover(true)}>
          {ready ? t('放弃输入并刷新','Discard draft and reload') : t('打开主账本','Open primary ledger')}
        </Button>}
      </div>
    </dialog>
  </>
}
