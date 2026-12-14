 
import { useI18n } from "../i18n"
import { useCallback, useEffect, useMemo, useState } from 'react'

import { accountsApi } from '../api/accounts'
import { workspaceApi } from '../api/workspaces'
import { ApiError, publicErrorMessage } from '../api/errors'
import { useRead } from '../api/useRead'
import { ReadNotice } from '../components/ReadNotice'
import { Banner as Alert } from '../components/layout/Banner'
import { RESIDUAL_RATE_MAX } from '../api/labels'
import type { CatalogChannel } from '../api/types'
import {
  Section, SectionBody, SECTION_GAP,
} from '../components/layout/Section'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Input } from '../components/ui/input'
import { Skeleton } from '../components/ui/skeleton'
import { ChannelLogo } from '../components/ChannelLogo'
import { MethodYears } from '../components/MethodYears'
import type { Method } from '../components/MethodYears'
import { localMonth, MonthInput } from '../components/MonthInput'
import { BASE, navigate } from '../router'

const OB_KEY = 'ledger.onboarding.v2'

const STEPS = [
  { key: 'accounts', label: ['账户', 'Accounts'] },
  { key: 'naming', label: ['命名', 'Names'] },
  { key: 'policy', label: ['政策', 'Policies'] },
  { key: 'assets', label: ['资产', 'Assets'] },
  { key: 'done', label: ['核对', 'Review'] },
] as const

type StepKey = typeof STEPS[number]['key']

interface Instance { channel: string; n: number }

interface FixedItem {
  name: string
  cost: string
  bought: string
  years: number
  method: Method
  residual: string
}

interface ObState {
  instances: Instance[]
  names: Record<string, string>
  policy: {
    capitalize_min: string
    crypto: 'fair_value' | 'cost'
    treatment: 'capitalize' | 'expense'
  }
  opening: FixedItem[]
}

const EMPTY: ObState = {
  instances: [], names: {},
  policy: { capitalize_min: '500', crypto: 'fair_value', treatment: 'capitalize' },
  opening: [],
}

function loadState(key: string): ObState {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return EMPTY
    return { ...EMPTY, ...JSON.parse(raw) as ObState }
  } catch {
    return EMPTY
  }
}

const ikey = (i: Instance) => `${i.channel}:${i.n}`

function orderedInstances(instances: Instance[], order: string[]): Instance[] {
  return [...instances].sort((a, b) =>
    (order.indexOf(a.channel) - order.indexOf(b.channel))
    || (a.n - b.n))
}

function Steps({ steps, at, maxDone, routeBase, disabled }: {
  disabled: boolean
  steps: readonly (typeof STEPS)[number][]; at: number; maxDone: number; routeBase: string
}) {
  const { t: uiText } = useI18n()
  return (
    <nav className="flex flex-wrap items-start gap-x-1 lg:sticky lg:top-20 lg:flex-col lg:gap-y-1" aria-label={uiText("初始化步骤", "Setup steps")}>
      {steps.map((s, i) => {
        const cur = i === at
        const clickable = !disabled && (i < at || i <= maxDone)
        return <button key={s.key} type="button" disabled={!clickable} aria-current={cur ? 'step' : undefined}
          onClick={() => clickable && navigate(`${routeBase}/${s.key}`)}
          className={'min-h-10 flex-auto rounded-input px-1 py-2 text-sm sm:px-2 sm:text-table focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none lg:w-full lg:px-3 lg:text-left ' +
            (cur ? 'bg-bg-neutral font-bold text-ink' : 'text-ink-2 enabled:hover:text-forest disabled:text-ink-3')}>
          {uiText(s.label[0], s.label[1])}
        </button>
      })}
    </nav>
  )
}

function BigOption({ selected, onClick, title }: {
  selected: boolean; onClick: () => void; title: string
}) {
  return (
    <button type="button" aria-pressed={selected} onClick={onClick}
            className={`min-w-[240px] flex-1 rounded-input border px-4 py-3.5 text-left
                        transition-colors ${
                          selected ? 'border-transparent bg-bright text-on-bright'
                            : 'border-line bg-bg text-ink-2 hover:bg-bg-neutral'}`}>
      <div className="text-sm font-bold">{title}</div>
    </button>
  )
}













function OnboardingSkeleton() {
  return (
    <div className={SECTION_GAP} aria-busy>
      <div><Skeleton className="h-5 w-20" /></div>
      { }
      <div className="flex flex-wrap items-center gap-2.5 py-1.5">
        {STEPS.map((s) => (
          <span key={s.key} className="flex items-center gap-2">
            <Skeleton className="size-6 shrink-0 rounded-pill" />
            <Skeleton className="h-4 w-16" />
          </span>
        ))}
      </div>
      <div>
        <div className="flex flex-col gap-5">
          {Array.from({ length: 3 }, (_, group) => (
            <div key={group}>
              <Skeleton className="mb-2 h-3 w-20" />
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {Array.from({ length: 3 },
                  (_, i) => (
                    <div key={i}
                         className="flex items-center gap-3 rounded-input border border-line px-3.5 py-2.5">
                      <Skeleton className="size-[30px] shrink-0 rounded-pill" />
                      <Skeleton className="h-4 w-24" />
                    </div>
                  ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export function OnboardingPage({ step, draftScope, sampleId, routeBase = BASE + '/demo-onboarding' }: { step: string; draftScope: string; sampleId?: string; routeBase?: string }) {
  const { t: uiText } = useI18n()
  const draftKey = `${OB_KEY}:${draftScope}`
  const [ob, setOb] = useState<ObState>(() => loadState(draftKey))
  const [existing, setExisting] = useState(sampleId)
  const [settingUp, setSettingUp] = useState(!sampleId)
  const [opening, setOpening] = useState(false)
  const [creating, setCreating] = useState(false)
  const catalog = useRead(settingUp ? 'demo-onboarding-catalog' : null, () =>
    accountsApi.catalog().then(data => ({ channels: data.channels.filter(c => c.role !== 'enrichment'),
      limit: data.demo_max_instances })))
  const cat = catalog.data?.channels
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    window.localStorage.setItem(draftKey, JSON.stringify(ob))
  }, [ob, draftKey])

  const capitalize = ob.policy.treatment === 'capitalize'
  const steps = STEPS.filter(s => s.key !== 'assets' || capitalize)
  const requested = step === 'assets' && !capitalize ? 'done' : step
  const at = Math.max(0, steps.findIndex(s => s.key === requested))
  const current = steps[at]!.key
  const go = (k: StepKey) => { setErr(null); navigate(`${routeBase}/${k}`) }

  const byId = useCallback(
    (id: string) => cat?.find((c) => c.id === id) ?? null, [cat])

  const groups = useMemo(() => {
    const result = new Map<string, CatalogChannel[]>()
    for (const channel of cat ?? []) {
      const name = channel.group ? uiText(channel.group, channel.group_en || channel.group) : uiText('其他渠道', 'Other sources')
      const list = result.get(name) ?? []
      list.push(channel)
      result.set(name, list)
    }
    return [...result].map(([title, channels]) => ({ title, channels }))
  }, [cat, uiText])

  const order = useMemo(() => groups.flatMap((g) => g.channels.map((c) => c.id)),
    [groups])
  const insts = useMemo(() => orderedInstances(ob.instances, order),
    [ob.instances, order])

  const defaultName = useCallback((i: Instance) => {
    const c = byId(i.channel)
    if (!c) return ikey(i)
    const slot = c.instance_mode !== 'multiple' && c.slots?.[i.n - 1]
    const name = uiText(c.name, c.name_en || c.name)
    if (slot) return uiText(`${name}（${slot.name}）`, `${name} (${slot.name})`)
    return i.n === 1 ? name : `${name} ${i.n}`
  }, [byId, uiText])

  const nameOf = useCallback((i: Instance) =>
    ob.names[ikey(i)]?.trim() || defaultName(i), [ob.names, defaultName])

  const openDemo = async (id: string) => {
    setOpening(true)
    setErr(null)
    try {
      if (id !== draftScope) await workspaceApi.setWorkspace(id)
      window.location.replace(BASE)
    } catch (failure) {
      setErr(publicErrorMessage(failure, uiText('无法打开演示账本。', 'Could not open the demo ledger.')))
    } finally { setOpening(false) }
  }

  if (existing && !settingUp) return <div className={SECTION_GAP}>
    <h1 className="m-0 text-stat leading-tight font-bold text-ink">{uiText('演示账本', 'Demo ledger')}</h1>
    {err && <Alert tone="bad">{err}</Alert>}
    <div className="flex flex-wrap gap-3">
      <Button loading={opening} onClick={() => void openDemo(existing)}>{uiText('继续体验', 'Continue demo')}</Button>
      <Button variant="outline" disabled={opening} onClick={() => { setSettingUp(true); go('accounts') }}>
        {uiText('重新设置演示账本', 'Set up demo again')}
      </Button>
    </div>
  </div>

  if (!cat) return catalog.error
    ? <ReadNotice error={catalog.error} retry={catalog.retry} />
    : <OnboardingSkeleton />

  const maxDone = insts.length ? steps.length - 1 : 0

  return (
    <div className="grid min-w-0 items-start gap-6 pb-12 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-8">
      <Steps steps={steps} at={at} maxDone={maxDone} routeBase={routeBase} disabled={creating} />
      <div className="grid min-w-0 max-w-4xl gap-8">
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-3">
        <h1 className="m-0 text-stat leading-tight font-bold text-ink">{uiText("演示账本", "Demo ledger")}</h1>
        {existing && <Button size="sm" variant="link" className="px-0" disabled={creating} onClick={() => { setErr(null); setSettingUp(false) }}>
          {uiText('取消重置', 'Cancel reset')}
        </Button>}
      </div>
      <ReadNotice error={catalog.error} retained retry={catalog.retry} />
      {err && <Alert tone="bad">{err}</Alert>}

      {current === 'accounts' && <StepAccounts ob={ob} setOb={setOb} groups={groups}
                                 onNext={() => go('naming')} />}
      {current === 'naming' && <StepNaming ob={ob} setOb={setOb} insts={insts}
                               defaultName={defaultName} catalog={cat} maxInstances={catalog.data?.limit ?? 1}
                               onBack={() => go('accounts')}
                               onNext={() => go('policy')} />}
      {current === 'policy' && <StepPolicy ob={ob} setOb={setOb}
                               onBack={() => go('naming')}
                               onNext={() => go(capitalize ? 'assets' : 'done')} />}
      {current === 'assets' && <StepAssets ob={ob} setOb={setOb}
                               onBack={() => go('policy')}
                               onNext={() => go('done')} />}
      {current === 'done' && <StepDone ob={ob} insts={insts} nameOf={nameOf} busy={creating} setBusy={setCreating}
                             onBack={() => go(capitalize ? 'assets' : 'policy')} onErr={setErr}
                             resetting={Boolean(existing)} onExisting={(id) => { setExisting(id); setSettingUp(false) }}
                             onCreated={async id => { setExisting(id); setSettingUp(false); await openDemo(id) }} />}
      </div>
    </div>
  )
}

 

interface Group { title: string; channels: CatalogChannel[] }

function StepAccounts({ ob, setOb, groups, onNext }: {
  ob: ObState; setOb: (f: (s: ObState) => ObState) => void
  groups: Group[]
  onNext: () => void
}) {
  const { t: uiText } = useI18n()
  const countOf = (id: string) =>
    ob.instances.filter((i) => i.channel === id).length

  const toggle = (id: string) =>
    setOb((s) => {
      const has = s.instances.some((i) => i.channel === id)
      if (!has) {
        return { ...s, instances: [...s.instances, { channel: id, n: 1 }] }
      }
       
      const gone = s.instances.filter((i) => i.channel === id).map(ikey)
      const names = { ...s.names }
      for (const k of gone) delete names[k]
      return {
        ...s,
        instances: s.instances.filter((i) => i.channel !== id),
        names,
      }
    })

  return (
    <>
      <Section id="onboarding-accounts">
        <div role="group" aria-label={uiText("选择账户", "Select account")} className="flex flex-col gap-5">
          {groups.map((g) => (
            <div key={g.title}>
              <div className="mb-2 text-min font-bold text-ink-3">{g.title}</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {g.channels.map((c) => {
                  const cnt = countOf(c.id)
                  return (
                    <button key={c.id} type="button" aria-pressed={cnt > 0}
                            onClick={() => toggle(c.id)}
                            className={`flex items-center gap-3 rounded-input border
                                        px-3.5 py-2.5 text-left transition-colors ${
                                          cnt ? 'border-transparent bg-bright text-on-bright'
                                            : 'border-line bg-bg text-ink-2 hover:bg-bg-neutral'}`}>
                      <ChannelLogo id={c.id} />
                      <span className="min-w-0 font-bold [overflow-wrap:anywhere]">
                        {uiText(c.name, c.name_en || c.name)}{cnt > 1 ? ` × ${cnt}` : ''}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      </Section>
      <div className="flex flex-wrap items-center gap-3">
        <Button size="lg" disabled={!ob.instances.length} onClick={onNext}>
          {ob.instances.length
            ? uiText(`下一步（已选 ${ob.instances.length} 个）`, `Next (${ob.instances.length} selected)`)
            : uiText("至少选择一个账户", "Select at least one account")}
        </Button>
      </div>
    </>
  )
}





 

function StepNaming({ ob, setOb, insts, defaultName, catalog, maxInstances, onBack, onNext }: {
  ob: ObState; setOb: (f: (s: ObState) => ObState) => void
  insts: Instance[]; defaultName: (i: Instance) => string
  catalog: CatalogChannel[]
  maxInstances: number
  onBack: () => void; onNext: () => void
}) {
  const { t: uiText } = useI18n()
  const limit = (id: string) => {
    const c = catalog.find(channel => channel.id === id)
    return c?.instance_mode === 'multiple' || c?.instance_mode === 'tail' ? maxInstances
      : c?.instance_mode === 'fixed_slots' || !c?.instance_mode ? c?.slots?.length ?? 1 : 1
  }
  const addOne = (id: string) =>
    setOb((s) => {
      const ns = s.instances.filter((i) => i.channel === id).map((i) => i.n)
      if (ns.length >= limit(id)) return s
      const n = (ns.length ? Math.max(...ns) : 0) + 1
      return { ...s, instances: [...s.instances, { channel: id, n }] }
    })

  const removeLast = (id: string) =>
    setOb((s) => {
      const ns = s.instances.filter((i) => i.channel === id).map((i) => i.n)
      if (!ns.length) return s
      const last = Math.max(...ns)
      const names = { ...s.names }
      delete names[`${id}:${last}`]
      return {
        ...s,
        instances: s.instances.filter(
          (i) => !(i.channel === id && i.n === last)),
        names,
      }
    })

  const channels = [...new Set(insts.map((i) => i.channel))]

  return (
    <>
      <Section id="onboarding-naming">
        <SectionBody>
          <div className="flex flex-col">
            {insts.map((i) => {
              const cnt = insts.filter((x) => x.channel === i.channel).length
              const isLast = i.n === Math.max(
                ...insts.filter((x) => x.channel === i.channel).map((x) => x.n))
              return (
                <div key={ikey(i)}
                     className="flex flex-wrap items-center gap-3 py-3 first:pt-0">
                  <span className="flex min-w-[160px] items-center gap-2.5 text-sm text-ink">
                    <ChannelLogo id={i.channel} size={26} />
                    <span>{defaultName(i)}</span>
                  </span>
                  <Input size="compact" className="w-60"
                         aria-label={uiText(defaultName(i) + "的账户名称", defaultName(i) + " account name")} placeholder={defaultName(i)}
                         value={ob.names[ikey(i)] ?? ''}
                         onChange={(e) => setOb((s) => ({
                           ...s, names: { ...s.names, [ikey(i)]: e.target.value },
                         }))} />
                  {
}
                  {cnt > 1 && isLast && (
                    <Button size="icon-xs" variant="ghost"
                            aria-label={uiText("移除这个账户", "Remove account")} title={uiText("移除这个账户", "Remove account")}
                            className="text-ink-3 hover:text-neg"
                            onClick={() => removeLast(i.channel)}>
                      <span aria-hidden="true">×</span>
                    </Button>
                  )}
                </div>
              )
            })}
          </div>
          <div className="flex flex-wrap gap-2 pt-3">
            {channels.filter(id => insts.filter(i => i.channel === id).length < limit(id)).map((id) => (
              <Button key={id} size="sm" variant="secondary" onClick={() => addOne(id)}>
                {uiText("＋ 再加一个", "+ Add another ")}{defaultName({ channel: id, n: 1 }).replace(/（.*/, '')}
              </Button>
            ))}
          </div>
        </SectionBody>
      </Section>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="link" className="px-0" onClick={onBack}>{uiText("上一步", "Back")}</Button>
        <Button onClick={onNext}>{uiText("下一步", "Next")}</Button>
      </div>
    </>
  )
}

 

function StepPolicy({ ob, setOb, onBack, onNext }: {
  ob: ObState; setOb: (f: (s: ObState) => ObState) => void
  onBack: () => void; onNext: () => void
}) {
  const { t: uiText } = useI18n()
  const p = ob.policy
  const set = (patch: Partial<ObState['policy']>) =>
    setOb((s) => ({ ...s, policy: { ...s.policy, ...patch } }))
  const capitalize = p.treatment === 'capitalize'
  const minOk = !capitalize
    || (/^[0-9]+$/.test(p.capitalize_min) && Number(p.capitalize_min) >= 1)

  return (
    <>
      <Section id="onboarding-policy">
        <SectionBody className="flex flex-col gap-4">
          <div>
            <div className="mb-2 text-sm font-bold text-ink">{uiText("记账本位币", "Functional currency")}</div>
            <div className="flex flex-wrap items-center gap-3">
              <Badge>{uiText("人民币 CNY", "Chinese yuan (CNY)")}</Badge>
            </div>
          </div>

          { }
          <div className="pt-4">
            <div className="mb-2 text-sm font-bold text-ink">
              {uiText("大件购置", "Large purchases")}
            </div>
            <div className="flex flex-wrap gap-2.5">
              <BigOption selected={!capitalize} onClick={() => set({ treatment: 'expense' })}
                         title={uiText("一次性计入费用", "Expense immediately")} />
              <BigOption selected={capitalize} onClick={() => set({ treatment: 'capitalize' })}
                         title={uiText("计入固定资产，按期折旧", "Capitalize and depreciate")} />
            </div>
          </div>

          {capitalize && (
            <div className="pt-4">
              <div className="mb-2 text-sm font-bold text-ink">
                {uiText("固定资产确认门槛", "Capitalization threshold")}
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                <Input aria-label={uiText("固定资产确认门槛（元）", "Capitalization threshold (CNY)")} aria-invalid={!minOk || undefined} inputMode="numeric"
                       className="h-9 w-28" value={p.capitalize_min}
                       onChange={(e) => set({ capitalize_min: e.target.value.trim() })} />
                <span className="text-min text-ink-3">
                  CNY
                </span>
              </div>
            </div>
          )}

          <div className="pt-4">
            <div className="mb-2 text-sm font-bold text-ink">{uiText("加密资产计量", "Crypto valuation")}</div>
            <div className="flex flex-wrap gap-2.5">
              <BigOption selected={p.crypto === 'fair_value'}
                         onClick={() => set({ crypto: 'fair_value' })}
                         title={uiText("公允价值法", "Fair value")} />
              <BigOption selected={p.crypto === 'cost'} onClick={() => set({ crypto: 'cost' })}
                         title={uiText("成本法", "Cost")} />
            </div>
          </div>
        </SectionBody>
      </Section>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="link" className="px-0" onClick={onBack}>{uiText("上一步", "Back")}</Button>
        <Button disabled={!minOk} onClick={onNext}>
          {minOk ? uiText("下一步", "Next") : uiText("先把确认门槛填成正整数", "Enter a positive whole number for the threshold.")}
        </Button>
      </div>
    </>
  )
}





const PRESETS = [['手机', 'Phone'], ['笔记本电脑', 'Laptop'], ['相机', 'Camera'], ['家用电器', 'Appliance']] as const

function StepAssets({ ob, setOb, onBack, onNext }: {
  ob: ObState; setOb: (f: (s: ObState) => ObState) => void
  onBack: () => void; onNext: () => void
}) {
  const { t: uiText } = useI18n()
  const addItem = (name: string) =>
    setOb((s) => ({
      ...s,
      opening: [...s.opening, {
        name, cost: '', bought: '', years: 3,
        method: 'straight_line', residual: '10',
      }],
    }))
  const patchItem = (i: number, patch: Partial<FixedItem>) =>
    setOb((s) => ({
      ...s,
      opening: s.opening.map((x, j) => (j === i ? { ...x, ...patch } : x)),
    }))
  const dropItem = (i: number) =>
    setOb((s) => ({ ...s, opening: s.opening.filter((_, j) => j !== i) }))

   
  const problems: string[] = []
  for (const x of ob.opening) {
    const who = x.name.trim() || uiText('未命名资产', 'Unnamed asset')
    if (!x.name.trim()) problems.push(uiText('缺少资产名称', 'Missing asset name'))
    if (!/^[0-9]+(\.[0-9]+)?$/.test(x.cost) || Number(x.cost) <= 0) {
      problems.push(uiText(`「${who}」缺买入价`, `Missing purchase price for ${who}`))
    }
    if (!/^[0-9]{4}-[0-9]{2}$/.test(x.bought)) {
      problems.push(uiText(`「${who}」缺购置月份`, `Missing purchase month for ${who}`))
    }
    if (!/^[0-9]+(\.[0-9]+)?$/.test(x.residual) || Number(x.residual) > RESIDUAL_RATE_MAX) {
      problems.push(uiText(`「${who}」的残值率应在 0-${RESIDUAL_RATE_MAX} 之间`, `Residual rate for ${who} must be 0–${RESIDUAL_RATE_MAX}%`))
    }
  }

  return (
    <>
      <Section id="onboarding-assets">
        <SectionBody className="flex flex-col gap-3">
          <div className="flex flex-wrap gap-2">
            {PRESETS.map(([zh, en]) => (
              <Button key={zh} size="sm" variant="secondary" onClick={() => addItem(uiText(zh, en))}>
                ＋ {uiText(zh, en)}
              </Button>
            ))}
            <Button size="sm" variant="secondary" onClick={() => addItem('')}>{uiText("＋ 其他", "+ Other")}</Button>
          </div>
          {ob.opening.map((x, i) => (
            <div key={i}
                 className="grid min-w-0 gap-3 py-3">
              <div className="flex min-w-0 flex-wrap items-center gap-2.5">
              <Input aria-label={uiText('资产名称', 'Asset name')} aria-invalid={!x.name.trim() || undefined}
                     size="compact" className="min-w-0 flex-1 basis-32 sm:max-w-56" placeholder={uiText("资产名称", "Asset name")}
                     value={x.name}
                     onChange={(e) => patchItem(i, { name: e.target.value })} />
              <Input aria-invalid={!/^[0-9]+(\.[0-9]+)?$/.test(x.cost) || undefined}
                     size="compact" className="w-36" aria-label={uiText("买入价（元）", "Cost (CNY)")} placeholder={uiText("买入价（元）", "Cost (CNY)")}
                     inputMode="decimal" value={x.cost}
                     onChange={(e) => patchItem(i, { cost: e.target.value.trim() })} />
              <span className="flex items-center gap-1.5">
                <span className="text-min text-ink-3">{uiText("购于", "Purchased")}</span>
                <MonthInput value={x.bought} max={localMonth()} invalid={!x.bought}
                            label={uiText("购置月份", "Purchase month")} placeholder={uiText("购置月份", "Month")}
                            onChange={(v) => patchItem(i, { bought: v })} />
              </span>
              </div>
              <div className="flex min-w-0 flex-wrap items-center gap-2.5">
              <MethodYears method={x.method} lifeMonths={x.years * 12} residual={x.residual}
                           onMethod={(m) => patchItem(i, { method: m })}
                           onLifeMonths={(months) => patchItem(i, { years: months / 12 })}
                           onResidual={(r) => patchItem(i, { residual: r })} />
              <Button size="icon-xs" variant="ghost"
                      aria-label={uiText("移除这一件", "Remove item")} title={uiText("移除这一件", "Remove item")}
                      className="text-ink-3 hover:text-neg"
                      onClick={() => dropItem(i)}>
                <span aria-hidden="true">×</span>
              </Button>
              </div>
            </div>
          ))}
        </SectionBody>
      </Section>

      {problems.length > 0 && <Alert tone="warn">{problems.map((problem, i) => <div key={i}>{problem}</div>)}</Alert>}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="link" className="px-0" onClick={onBack}>{uiText("上一步", "Back")}</Button>
        <Button disabled={problems.length > 0} onClick={onNext}>
          {uiText("下一步", "Next")}
        </Button>
      </div>
    </>
  )
}

 

function StepDone({ ob, insts, nameOf, onBack, onErr, resetting, onExisting, onCreated, busy, setBusy }: {
  busy: boolean; setBusy: (busy: boolean) => void
  resetting: boolean; onExisting: (id: string) => void; onCreated: (id: string) => Promise<void>
  ob: ObState; insts: Instance[]; nameOf: (i: Instance) => string
  onBack: () => void; onErr: (m: string) => void
}) {
  const { t: uiText } = useI18n()

  const capitalize = ob.policy.treatment === 'capitalize'
  const fixedCount = capitalize ? ob.opening.length : 0

  const provision = async () => {
    if (busy) return
    setBusy(true)
    const payload = {
      ...(resetting ? { reset_existing: true } : {}),
      assets: insts.map((i) => ({
        channel: i.channel, n: i.n,
        label: ob.names[ikey(i)]?.trim() || '',
      })),
      policy: {
        capitalize_min: Number(ob.policy.capitalize_min) || 500,
        default_life_years: 3,
        crypto_measurement: ob.policy.crypto,
        fixed_assets_method: 'straight_line',
        fixed_assets_treatment: ob.policy.treatment,
      },
      opening_assets: capitalize ? ob.opening.map((x) => ({
        name: x.name.trim(), cost: Number(x.cost),
        bought: x.bought, life_years: x.years, method: x.method,
        residual_pct: Number(x.residual),
      })) : [],
    }
    try {
      const result = await workspaceApi.demoProvision(payload)
      await onCreated(result.workspace)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409 &&
          (failure.body as { code?: string } | null)?.code === 'demo_exists') {
        try {
          const latest = await workspaceApi.workspaces()
          const sample = latest.workspaces.find(row => row.role === 'sample' && row.exists)
          if (sample) { onExisting(sample.id); return }
        } catch {   }
      }
      onErr(publicErrorMessage(failure, uiText('无法生成演示账本。', 'Could not create the demo ledger.')))
    } finally { setBusy(false) }
  }

  return (
    <>
      <Section id="onboarding-done">
        <SectionBody>
          <dl className="m-0 grid min-w-0 gap-x-6 gap-y-2 text-table sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-y-5">
            <dt className="font-bold">{uiText(`账户（${insts.length}）`, `Accounts (${insts.length})`)}</dt>
            <dd className="m-0 flex min-w-0 flex-wrap gap-x-4 gap-y-1 wrap-anywhere">
              {insts.length ? insts.map(i => <span key={ikey(i)}>{nameOf(i)}</span>) : '—'}
            </dd>
            <dt className="mt-3 font-bold sm:mt-0">{uiText("会计政策", "Accounting policies")}</dt>
            <dd className="m-0 space-y-2">
              <div>{uiText("记账本位币", "Functional currency")} CNY</div>
              <div>{uiText("大件购置", "Large purchases")} {capitalize
                ? uiText(`按期折旧（确认门槛 ${ob.policy.capitalize_min} 元）`, `Depreciate from ${ob.policy.capitalize_min} CNY`)
                : uiText("一次性计入费用", "Expense immediately")}</div>
              <div>{uiText("加密资产", "Crypto assets")} {ob.policy.crypto === 'fair_value' ? uiText("公允价值法", "Fair value") : uiText("成本法", "Cost")}</div>
            </dd>
            {capitalize && <>
              <dt className="mt-3 font-bold sm:mt-0">{uiText("期初大件", "Existing assets")}</dt>
              <dd className="m-0">{fixedCount ? uiText(`${fixedCount} 项`, String(fixedCount)) : uiText("无", "None")}</dd>
            </>}
          </dl>
          {resetting && <Alert className="mt-6" tone="warn">{uiText(
            "重置将清空当前演示账本中的所有记录和报表，无法撤销。",
            "Resetting permanently removes all entries and reports from the current demo ledger."
          )}</Alert>}
        </SectionBody>
      </Section>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="link" className="px-0" disabled={busy} onClick={onBack}>{uiText("上一步", "Back")}</Button>
        <Button loading={busy} disabled={!insts.length} variant={resetting ? 'danger-solid' : 'default'} onClick={() => void provision()}>
          {resetting ? uiText("确认重置演示账本", "Confirm demo reset") : uiText("生成演示账本", "Create demo ledger")}
        </Button>
      </div>
    </>
  )
}
