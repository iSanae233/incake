import { useRef, useState } from 'react'
import type { WorkspaceList } from '../../api/types'
import { workspaceApi } from '../../api/workspaces'
import { observeWorkspace, suspendWorkspace } from '../../api/transport'
import { useI18n } from '../../i18n'
import { BASE, requestLeave } from '../../router'

export function useWorkspaceSwitch(data: WorkspaceList | null) {
  const { t } = useI18n()
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const switching = useRef(false)

  const switchAfterLeave = async (id: string) => {
    if (switching.current || !data || !id || id === data.current) return
    switching.current = true
    setPending(true)
    setFailure('')
    try {
      await workspaceApi.setWorkspace(id, 'none').catch(() => null)
      const observed = await observeWorkspace().catch(() => null)
      if (observed === id) {
        window.location.replace(BASE)
        return
      }
      const name = data.workspaces.find(workspace => workspace.id === data.current)?.name ?? data.current
      if (observed === data.current) {
        setFailure(t(`切换失败，仍在使用「${name}」。`, `Switch failed. Still using “${name}”.`))
      } else {
        setFailure(t('未能确认目标账本，请重新核对。', 'Could not verify the target ledger. Check the selection.'))
        suspendWorkspace()
      }
    } finally {
      switching.current = false
      setPending(false)
    }
  }
  const switchTo = (id: string) => requestLeave(() => switchAfterLeave(id))

  return { pending, failure, switchTo, switchAfterLeave }
}
