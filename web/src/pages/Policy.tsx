import { policyGroupLabel, policyItemLabel } from '../lib/policyLanguage'
import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ApiError, publicErrorMessage } from '../api/errors'
import { policyApi } from '../api/policyAssets'
import type { PolicyCatalog, PolicyCatalogItem } from '../api/policyTypes'
import { acceptRead, invalidateReadPaths, readContext, readPath, subscribeReads } from '../api/readCache'
import { useRead, useViewState } from '../api/useRead'
import { MonthInput } from '../components/MonthInput'
import { PolicyEditor } from '../components/policy/PolicyEditor'
import { PolicyHistory, PolicyValue } from '../components/policy/PolicyFacts'
import { ReadNotice } from '../components/ReadNotice'
import { Banner } from '../components/layout/Banner'
import { Section, SectionHead, SECTION_GAP } from '../components/layout/Section'
import { Button } from '../components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '../components/ui/dialog'
import { Skeleton } from '../components/ui/skeleton'
import { focusNavigationAnchor } from '../lib/scroll'
import { goCorrection } from '../lib/correctionUi'
import { BASE, navigate } from '../router'

function recoveryRequired(failure: unknown) {
  return failure instanceof ApiError
    && (failure.body as { code?: string } | null)?.code === 'policy_recovery_required'
}

const acquisitionOrder = ['fixed_assets.treatment', 'fixed_assets.capitalize_min']

function grouped(items: PolicyCatalogItem[]) {
  const result = new Map<string, PolicyCatalogItem[]>()
  const rank = (item: PolicyCatalogItem) => {
    const index = acquisitionOrder.indexOf(item.key)
    return index < 0 ? acquisitionOrder.length : index
  }
  for (const item of [...items].sort((a, b) => rank(a) - rank(b))) {
    const group = result.get(item.group)
    if (group) group.push(item)
    else result.set(item.group, [item])
  }
  return [...result]
}

function CatalogRow({ item, action }: { item: PolicyCatalogItem; action?: React.ReactNode }) {
  const { t } = useI18n()
  return <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 py-2 @min-[36rem]/policy:grid-cols-[minmax(0,1fr)_8.5rem]" data-policy-catalog-key={item.key}>
    <div className="grid min-w-0 gap-x-4 gap-y-1 text-sm @min-[36rem]/policy:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <span className="font-bold text-ink">{policyItemLabel(item.key, item.label, t)}</span>
      <div className="min-w-0 text-ink-2 [overflow-wrap:anywhere]">
        <PolicyValue value={item.effective_value} item={item} unknown={item.editor?.type === 'symbol' ? t('未设置', 'Not set') : t('未记录', 'Not recorded')}/>
      </div>
    </div>
    {action && <div className="justify-self-end">{action}</div>}
  </div>
}

export function PolicyPage() {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <LedgerPolicy key={ledger}/>
}

function LedgerPolicy() {
  const { t: uiText } = useI18n()
  const [month, setMonth] = useViewState<string>('policy.catalog-month', '')
  const path = readPath('/api/policy', {month})
  const read = useRead(path, () => policyApi.policy(month || undefined))
  const catalog = read.data
  const lastCatalog = useRef<PolicyCatalog | null>(null)
  if (catalog) lastCatalog.current = catalog
  const active = catalog ?? lastCatalog.current
  const [draft, setDraft] = useState<{ selection: string[]; initialMonth: string } | null>(null)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState('')
  const [pendingLeave, setPendingLeave] = useState<(() => unknown) | null>(null)
  const writeGuard = useRef(false)
  const dirtyGuard = useRef(false)
  const draftFocus = useRef<HTMLDivElement>(null)
  const wasEditing = useRef(false)

  useLayoutEffect(() => {
    if (draft && !wasEditing.current) focusNavigationAnchor(draftFocus.current)
    wasEditing.current = Boolean(draft)
  }, [draft])

  useEffect(() => {
    const leave = (event: Event) => {
      if (!writeGuard.current && !dirtyGuard.current) return
      event.preventDefault()
      if (!writeGuard.current) setPendingLeave(() => (event as CustomEvent<{proceed: () => unknown}>).detail.proceed)
    }
    const unload = (event: BeforeUnloadEvent) => {
      if (writeGuard.current || dirtyGuard.current) { event.preventDefault(); event.returnValue = '' }
    }
    window.addEventListener('ledger:leave', leave)
    window.addEventListener('beforeunload', unload)
    return () => { window.removeEventListener('ledger:leave', leave); window.removeEventListener('beforeunload', unload) }
  }, [])

  const setWriting = (value: boolean) => { writeGuard.current = value; setBusy(value) }
  const updateDirty = (value: boolean) => { dirtyGuard.current = value; setDirty(value) }
  const closeDraft = () => { setDraft(null); updateDirty(false) }
  const recovery = useRead(recoveryRequired(read.failure) ? '/api/policy/recovery' : null, policyApi.policyRecovery)
  const [recoveryError, setRecoveryError] = useState<string | null>(null)
  const completeRecovery = async (token: string) => {
    if (writeGuard.current) return
    const owner = readContext()
    setRecoveryError(null)
    setWriting(true)
    try {
      const outcome = await policyApi.finishPolicyRecovery(token)
      if (owner !== readContext()) return
      const info = await policyApi.policy(month || undefined)
      if (owner !== readContext()) return
      if (!info.amendments.some(decision => decision.id === outcome.id)) throw new ApiError(0, uiText('尚未查到变更记录。', 'Change record unavailable.'))
      acceptRead(path, info)
      setSaved(uiText('政策修订已登记', 'Policy change recorded'))
      closeDraft()
    } catch (error) {
      if (owner === readContext()) {
        setRecoveryError(publicErrorMessage(error, uiText('修订未完成，请刷新。', 'Amendment incomplete. Reload to check.')))
        invalidateReadPaths('/api/policy')
      }
    } finally {
      if (owner === readContext()) setWriting(false)
    }
  }

  if (recoveryRequired(read.failure)) return <Section>
    <SectionHead title={uiText("待完成的修订", "Pending policy amendment")}/>
    {recovery.error && <ReadNotice error={recovery.error} retry={recovery.retry}/>}
    {recoveryError && <Banner tone="warn">{recoveryError}</Banner>}
    {!recovery.error && (recovery.busy ? <Skeleton className="h-20 w-full"/> : recovery.data?.pending ? <div className="mt-2 space-y-2 text-sm">
      <p className="m-0">{recovery.data.pending.summary}</p>
      <p className="m-0 text-min text-ink-3">{recovery.data.pending.effective_from} {uiText("生效", "Effective")}</p>
      <Button type="button" loading={busy} disabled={busy}
        onClick={() => { void completeRecovery(recovery.data!.pending!.token) }}>{uiText("完成修订", "Complete amendment")}</Button>
    </div> : <ReadNotice error={read.error} retry={read.retry}/>)}
  </Section>

  if (!active) return read.error ? <ReadNotice error={read.error} retry={read.retry}/> : <Skeleton className="h-32 w-full"/>
  const keys = new Map(active.keys.map(item => [item.key, item]))
  const editable = active.keys.filter(item => item.editable)
  const baselineNeeded = active.keys.some(item => item.availability.code === 'baseline_required')
  const issuedMeasurement = active.keys.find(item => item.availability.code === 'measurement_basis' && item.editor?.type === 'choice')
  const earliestAvailable = editable.length > 0 ? catalog?.earliest_effective : null

  const begin = (item: PolicyCatalogItem) => {
    if (read.busy || read.error || busy) return
    setDraft(old => old ? { ...old, selection: [...new Set([...old.selection, item.key])] } : {
      selection: [item.key],
      initialMonth: item.availability.effective_from
        ?? (active.earliest_effective && active.earliest_effective > active.value_month ? active.earliest_effective : active.value_month),
    })
  }

  const advanced = editable.filter(item => item.tier === 'technical')
  const sections = (settings: PolicyCatalogItem[]) => grouped(settings).map(([group, items]) =>
    <Section key={group} className="@container/policy w-full max-w-3xl space-y-2">
      <SectionHead title={policyGroupLabel(group, uiText)}/>
      {items.map(item => <CatalogRow key={item.key} item={item} action={
        draft?.selection.includes(item.key) ? <span className="text-min text-ink-3">{uiText("已加入草案", "Added to draft")}</span> :
          <Button type="button" variant="outline" size="sm" disabled={read.busy || Boolean(read.error) || busy}
                  onClick={() => begin(item)}>{draft ? uiText("加入草案", "Add to draft") : uiText("调整", "Edit")}</Button>
      }/>)}
    </Section>)

  return <div className={SECTION_GAP} data-policy-value-month={catalog && !read.busy ? catalog.value_month : undefined}>
    <h1 className="sr-only">{uiText("会计政策", "Accounting policies")}</h1>
    <div className="space-y-2">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <p className="m-0 mb-1 text-min text-ink-3">{uiText("查看月份", "View month")}</p>
          <MonthInput value={month || active.value_month} onChange={value => { if (!writeGuard.current) setMonth(value) }} placeholder={uiText("查看月份", "View month")}/>
        </div>
        {month && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setMonth('')}>{uiText("最新政策", "Latest policy")}</Button>}
      </div>
      {!read.busy && (catalog?.last_issued_month || earliestAvailable) && <p className="m-0 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-ink-3">
        {catalog?.last_issued_month && <span>{uiText("报表已出到", "Reports issued through")} {catalog.last_issued_month}</span>}
        {earliestAvailable && <span>{uiText("一般变更最早生效月", "Changes effective from")} <time dateTime={earliestAvailable}>{earliestAvailable}</time></span>}
      </p>}
      {read.busy && <p role="status" className="m-0 text-sm text-ink-3">{uiText("正在读取所选月份…", "Loading selected month…")}</p>}
      {read.error && <ReadNotice error={read.error} retained={Boolean(catalog)} retry={read.retry}/>}
      {saved && <Banner tone="ok">{saved}</Banner>}
    </div>

    {draft && <div ref={draftFocus} tabIndex={-1} className="min-w-0 space-y-3 rounded-input outline-none focus-visible:ring-3 focus-visible:ring-bright">
      <h2 className="m-0 text-body font-bold">{uiText("政策调整草案", "Draft policy changes")}</h2>
      <PolicyEditor catalog={active} selection={draft.selection} initialMonth={draft.initialMonth}
        viewBusy={read.busy || Boolean(read.error) || !catalog} onDirty={updateDirty}
        onBusy={setWriting} onCancel={() => dirty ? setPendingLeave(() => closeDraft) : closeDraft()}
        onRemove={key => {
          if (draft.selection.length === 1) closeDraft()
          else setDraft(old => old && { ...old, selection: old.selection.filter(item => item !== key) })
        }}
        onConflict={() => setSaved('')}
        onCorrection={id => { closeDraft(); goCorrection(id) }}
        onRecovery={() => { invalidateReadPaths('/api/policy'); read.retry() }}
        onReadback={async receipt => {
          const owner = readContext()
          const fresh = await policyApi.policy(month || undefined)
          if (owner !== readContext()) return
          if (!fresh.amendments.some(row => row.id === receipt.id)) throw new ApiError(0, uiText('已收到确认，请刷新变更记录。', 'Change confirmed. Reload the history.'))
          acceptRead(path, fresh)
          closeDraft()
          setSaved(uiText('政策修订已登记', 'Policy change recorded'))
        }}/>
    </div>}

    {catalog && <>
      {editable.length === 0 && <div className="flex flex-wrap items-center gap-3">
        <p className="m-0 text-sm text-ink-2">
          {baselineNeeded ? uiText("请先确认建账政策。", "Confirm opening policies first.") : uiText("暂无可调整的政策。", "No policies available to change.")}
        </p>
        {baselineNeeded && <Button type="button" variant="outline" size="sm"
          onClick={() => navigate(BASE + '/booking')}>{uiText("建账登记", "Go to opening balances")}</Button>}
      </div>}
      {sections(editable.filter(item => item.tier !== 'technical'))}
      {advanced.length > 0 && <details className="max-w-3xl" data-policy-advanced>
        <summary className="w-fit cursor-pointer text-sm font-bold">{uiText("高级设置", "Advanced settings")}</summary>
        <div className="mt-4 space-y-5">{sections(advanced)}</div>
      </details>}
      {issuedMeasurement && <section className="@container/policy w-full max-w-3xl">
        <CatalogRow item={issuedMeasurement}
          action={<span className="text-min text-ink-3">{uiText("出表后锁定", "Locked after reports are issued")}</span>}/>
      </section>}
      <PolicyHistory snapshot={catalog} catalog={keys}/>
    </>}

    <Dialog open={Boolean(pendingLeave)} onOpenChange={open => { if (!open) setPendingLeave(null) }}>
      <DialogContent>
        <DialogHeader><DialogTitle>{uiText("放弃政策草案？", "Discard policy draft?")}</DialogTitle></DialogHeader>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => setPendingLeave(null)}>{uiText("继续填写", "Keep editing")}</Button>
          <Button type="button" onClick={() => {
            const leave = pendingLeave
            setPendingLeave(null)
            closeDraft()
            leave?.()
          }}>{uiText("放弃草案", "Discard draft")}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
}
