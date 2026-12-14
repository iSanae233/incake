



















import { useI18n } from "../i18n"
import { MoreHorizontal } from 'lucide-react'
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator } from './ui/dropdown-menu'
import { useEffect, useId, useRef, useState } from 'react'

import { requestLeave } from '../router'
import { readContext } from '../api/readCache'
import { useReadRefresh } from '../api/useRead'
import { useWorkspaceSwitch } from '../hooks/setup/useWorkspaceSwitch'
import { workspaceApi, type LedgerManagementList } from '../api/workspaces'
import { ApiError, publicErrorMessage } from '../api/errors'
import type { WorkspaceList } from '../api/types'
import { enterSubmits, formErrorAttrs } from '../lib/form'
import { toastUnexpectedFailure } from '../lib/toast'
import { Badge } from './ui/badge'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { fieldInvalidProps } from './Field'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

 
 
const ERR = 'block rounded-input bg-neg-bg px-2.5 py-1.5 text-min text-neg'
  + ' animate-in fade-in-0 duration-quick'


const ROW =
  'flex w-full items-center gap-2.5 rounded-input px-3 py-2.5 text-left text-sm'
  + ' transition-colors hover:bg-bg-neutral focus-visible:ring-3'
  + ' focus-visible:ring-bright focus-visible:outline-none'

export function WorkspaceSettings() {
  const { t: uiText } = useI18n()
  const [data, setData] = useState<WorkspaceList | null>(null)
  const [ledgerList, setLedgerList] = useState<LedgerManagementList | false | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [name, setName] = useState('')
  const [policySourceId, setPolicySourceId] = useState('')
  const policySourceControlId = useId()
  const creating = useRef(false)
  const [uncertain, setUncertain] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<{ detail: string; field?: string } | null>(null)
  const [listError, setListError] = useState('')
  const { pending: switching, failure: switchError, switchTo, switchAfterLeave } = useWorkspaceSwitch(data)
  const readList = () => workspaceApi.workspaces()
    .then(value => { setData(value); setListError('') })
    .catch(failure => setListError(publicErrorMessage(failure, '暂时无法读取账本列表。')))
  const readLedgers = () => workspaceApi.ledgers()
    .then(setLedgerList)
    .catch(() => setLedgerList(false))
  useReadRefresh(() => Promise.all([readList(), readLedgers()]))

  useEffect(() => {
    void readList()
    void readLedgers()
  }, [])

  const notice = (text: string) => text && <p role="alert" className={ERR}>{text}</p>
  if (!data || ledgerList === null) return listError ? <div>
    {notice(listError)}<Button type="button" size="sm" variant="outline" onClick={() => { void readList() }}>{uiText("重试读取", "Retry")}</Button>
  </div> : <p role="status" className="m-0 text-min text-ink-3">{uiText("正在读取账本…", "Loading ledgers…")}</p>

  const cur = data.workspaces.find((w) => w.id === data.current)

  const items = data.workspaces.filter(w => w.exists)
  if (!ledgerList) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        {notice(switchError || listError)}
        {listError && <Button type="button" size="sm" variant="outline" onClick={() => { void readList() }}>{uiText("重试读取", "Retry")}</Button>}
        {switching && <p role="status" className="m-0 text-min text-ink-3">{uiText("正在切换账本…", "Switching ledgers…")}</p>}
        <span className="text-sm text-ink-2">{uiText("正在用：", "Current: ")}{cur?.name ?? data.current}</span>
        {items.filter(w => w.id !== data.current).map(w =>
          <Button key={w.id} size="sm" variant="secondary" disabled={switching} onClick={() => switchTo(w.id)}>
            {w.name}
          </Button>)}
      </div>
    )
  }

  const policySources = ledgerList.ledgers.filter(row => row.exists && row.policy_source_available)
  const selectedPolicySource = policySources.find(row => row.id === policySourceId)
  const productDefaults = uiText("产品默认", "Product defaults")
  const sourceUnavailable = Boolean(policySourceId && !selectedPolicySource)
  const sourceError = err?.field === 'policy_source_id' ? err.detail : sourceUnavailable
    ? uiText("所选账本的政策不可用，请重新选择。", "The selected ledger’s policy is unavailable. Choose another option.")
    : null
  const createBlocked = busy || switching || uncertain || !name.trim() || sourceUnavailable
  const resetForm = () => {
    setShowForm(false); setName(''); setPolicySourceId(''); setErr(null); setUncertain(false)
  }
  const create = () => {
    if (createBlocked || creating.current) return
    const ticket = readContext()
    const title = name.trim()
    let continued = false
    requestLeave(async () => {
      if (continued || creating.current || ticket !== readContext()) return
      continued = true
      creating.current = true
      setBusy(true)
      setErr(null)
      let received = false
      try {
        const row = await workspaceApi.createLedger(title, policySourceId || undefined)
        received = true
        const registry = await workspaceApi.ledgers()
        setLedgerList(registry)
        const target = registry.ledgers.filter(entry => entry.id === row?.id && entry.exists)
        if (!row?.id || row.name !== title || row.id === data.current ||
          data.workspaces.some(entry => entry.id === row.id) || registry.current !== data.current ||
          target.length !== 1 || target[0]?.name !== title) throw new Error()
        resetForm()
        await readList()
        await switchAfterLeave(row.id)
      } catch (e) {
        if (!received && e instanceof ApiError && e.status >= 400 && e.status < 500) {
          setErr({ detail: e.detail, field: (e.body as { field?: string } | null)?.field })
        } else {
          setUncertain(true)
          setErr({ detail: uiText('未能确认创建结果，请在列表中核对并选择账本。', 'Could not verify creation. Check the list and select the ledger.') })
          await Promise.all([readList(), readLedgers()])
        }
      } finally {
        creating.current = false
        setBusy(false)
      }
    })
  }

  return (
    <div className="flex flex-col gap-1">
      {notice(switchError || listError)}
        {listError && <Button type="button" size="sm" variant="outline" onClick={() => { void readList() }}>{uiText("重试读取", "Retry")}</Button>}
        {switching && <p role="status" className="m-0 text-min text-ink-3">{uiText("正在切换账本…", "Switching ledgers…")}</p>}
      {items.map((w) => (
        <LedgerRow key={w.id} w={w} current={data.current}
                   onSwitch={id => { if (!switching && !busy) switchTo(id) }}
                   onChanged={() => {
                     void readList()
                     void readLedgers()
                     setErr(null)
                   }} />
      ))}

      <div className="mt-3">
        {!showForm ? (
          <Button type="button" size="sm" variant="secondary"
                  onClick={() => setShowForm(true)}>
            {uiText("新建账本", "New ledger")}
          </Button>
        ) : (
          <form {...enterSubmits(create, createBlocked)} className="grid w-full min-w-0 gap-2">
            <Input value={name} placeholder={uiText("账本名字", "Ledger name")} autoFocus disabled={busy || uncertain}
                   className="w-full min-w-0" aria-label={uiText("账本名字", "Ledger name")}
                   {...fieldInvalidProps(err?.field === 'name' || undefined)}
                   onChange={(e) => { setName(e.target.value); setErr(null) }} />
            <label htmlFor={policySourceControlId} className="mt-2 text-min text-ink-3">
              {uiText("会计政策来源", "Accounting policy source")}
            </label>
            <Select value={policySourceId} disabled={busy || uncertain} size="compact" wrapLabels
                    onValueChange={(value) => { setPolicySourceId(value ?? ''); setErr(null) }}>
              <SelectTrigger id={policySourceControlId} className="w-full min-w-0"
                             {...fieldInvalidProps(Boolean(sourceError) || undefined)}
                             aria-describedby={sourceError ? `${policySourceControlId}-error` : undefined}>
                <SelectValue>{policySourceId
                  ? selectedPolicySource?.name ?? uiText("不可用账本", "Unavailable ledger") : productDefaults}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="">{productDefaults}</SelectItem>
                {policySources.map(row => <SelectItem key={row.id} value={row.id}>{row.name}</SelectItem>)}
              </SelectContent>
            </Select>
            {sourceError && <span id={`${policySourceControlId}-error`} role="alert"
                                  {...formErrorAttrs} className={ERR}>{sourceError}</span>}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {uncertain ? <Button type="button" size="sm" disabled={busy} onClick={() => { void readList(); void readLedgers() }}>
                {uiText("刷新账本列表", "Refresh ledgers")}
              </Button> : <Button type="submit" size="sm" disabled={createBlocked}>
                {uiText("确认", "Confirm")}
              </Button>}
              <Button type="button" size="sm" variant="outline" disabled={busy} onClick={resetForm}>
                {uiText("取消", "Cancel")}
              </Button>
            </div>
            {err && err.field !== 'policy_source_id' && <span {...formErrorAttrs} className={ERR}>{err.detail}</span>}
          </form>
        )}
      </div>
    </div>
  )
}











function LedgerRow({ w, current, onSwitch, onChanged }: {
  w: WorkspaceList['workspaces'][number]
  current: string
  onSwitch: (id: string) => void
  onChanged: () => void
}) {
  const { t: uiText } = useI18n()
  const [mode, setMode] = useState<'rename' | 'delete' | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const isCurrent = w.id === current
  const canDelete = w.can_delete && !isCurrent

  const start = (m: 'rename' | 'delete') => {
    setMode(m); setText(m === 'rename' ? w.name : ''); setErr(null)
  }

  if (mode === 'rename') {
    const rename = () => {
      setBusy(true); setErr(null)
      workspaceApi.renameLedger(w.id, text.trim())
        .then(() => { setMode(null); onChanged() })
        .catch((e: ApiError) => { setErr(e.detail); toastUnexpectedFailure(e, '没改名') })
        .finally(() => setBusy(false))
    }
    return (
      <form {...enterSubmits(rename, busy || !text.trim())}
            className="flex flex-col gap-1.5 px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Input value={text} autoFocus disabled={busy} placeholder={uiText("账本名字", "Ledger name")}
                 className="w-full min-w-0"
                 aria-invalid={err ? true : undefined}
                 onChange={(e) => { setText(e.target.value); setErr(null) }} />
          <Button type="submit" size="sm" disabled={busy || !text.trim()}>
            {uiText("改名", "Rename")}
          </Button>
          <Button type="button" size="sm" variant="outline" onClick={() => setMode(null)}>
            {uiText("取消", "Cancel")}
          </Button>
        </div>
        {err && <span {...formErrorAttrs} className={ERR}>{err}</span>}
      </form>
    )
  }

  if (mode === 'delete') {
    return (
      <div className="flex flex-col gap-1.5 px-3 py-2.5">
        <span className="block pb-1 text-min text-ink-3">
          {uiText("删除「", "Delete “")}{w.name}{uiText("」？账本将移入回收站。输入账本名确认。", "”? It will move to the trash. Enter the ledger name to confirm.")}
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <Input value={text} autoFocus disabled={busy} placeholder={w.name}
                 className="w-full min-w-0"
                 aria-invalid={err ? true : undefined}
                 onChange={(e) => { setText(e.target.value); setErr(null) }} />
          {
}
          <Button type="button" size="sm" variant="danger-solid"
                  disabled={busy || text.trim() !== w.name}
                  onClick={() => {
                    setBusy(true); setErr(null)
                    workspaceApi.deleteLedger(w.id, true)
                      .then(() => { setMode(null); onChanged() })
                      .catch((e: ApiError) => { setErr(e.detail); toastUnexpectedFailure(e, '没删掉') })
                      .finally(() => setBusy(false))
                  }}>
            {text.trim() === w.name ? uiText("确认删除", "Confirm deletion") : uiText("名字要一致", "Enter the exact name")}
          </Button>
          <Button type="button" size="sm" variant="outline" onClick={() => setMode(null)}>
            {uiText("取消", "Cancel")}
          </Button>
        </div>
        {err && <span {...formErrorAttrs} className={ERR}>{err}</span>}
      </div>
    )
  }

  return (
    <div className="group/row flex items-center gap-1">
      <button type="button"
              className={`${ROW} min-w-0 flex-1${
                isCurrent ? ' bg-bg-neutral font-bold text-forest' : ' text-ink-2'}`}
              onClick={() => onSwitch(w.id)}>
        <span className="min-w-0 flex-1 truncate">{w.name}</span>
        {w.role === 'sample' && <Badge variant="ok">{uiText("演示", "Demo")}</Badge>}
        {isCurrent && <span className="text-min text-forest">{uiText("正在用", "Current")}</span>}
      </button>
      {(w.can_rename || canDelete) && (
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button type="button" size="icon-sm" variant="secondary" aria-label={uiText('管理账本：'+w.name, 'Manage ledger ' + w.name)}/> }>
            <MoreHorizontal/>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {w.can_rename && <DropdownMenuItem onClick={()=>start('rename')}>{uiText("改名", "Rename")}</DropdownMenuItem>}
            {canDelete&&<>{w.can_rename && <DropdownMenuSeparator/>}<DropdownMenuItem variant="destructive" onClick={()=>start('delete')}>{uiText("删除", "Delete")}</DropdownMenuItem></>}
          </DropdownMenuContent>
        </DropdownMenu>

      )}
    </div>
  )
}
