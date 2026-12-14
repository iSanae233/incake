import { useI18n } from "../i18n"
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { InitDraft, Initialization } from '../api/initializationTypes'
import type { CatalogChannel } from '../api/types'
import { useInitialization } from '../hooks/useInitialization'
import { BASE, navigate } from '../router'
import { Field } from '../components/Field'
import { Input } from '../components/ui/input'
import { Button } from '../components/ui/button'
import { Banner } from '../components/layout/Banner'
import { Section, SectionHead } from '../components/layout/Section'
import { CakeWait } from '../components/CakeWait'
import { ChannelLogo } from '../components/ChannelLogo'
import { InitializationAccounts } from '../components/setup/InitializationAccounts'
import { BalanceFacts, factsGrid, InitializationSettings, openingDate, PolicyFacts, StarterRules } from '../components/setup/InitializationSettings'
import { enterSubmits } from '../lib/form'
import { scrollElementIntoView } from '../lib/scroll'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../components/ui/dialog'

const STEPS = [
  { key: 'accounts', label: ['账户', 'Accounts'], title: ['创建账本', 'Create a ledger'] },
  { key: 'settings', label: ['设置', 'Settings'], title: ['初始设置', 'Ledger settings'] },
  { key: 'review', label: ['核对', 'Review'], title: ['核对建账信息', 'Review your ledger'] },
] as const
const issueStep = (field: string) => /^(ledger_name|accounts|managed_accounts)(\.|$)/.test(field)
  && !/^managed_accounts\.\d+\.opening_balance$/.test(field) ? 0 : 1

function Review({ draft, server, catalog }: { draft: InitDraft; server: Initialization; catalog: CatalogChannel[] }) {
  const { t: uiText } = useI18n()
  const asOf = openingDate(draft.start_month)
  const managed = draft.managed_accounts ?? []
  return <div className="grid gap-7">
    <dl className={factsGrid}>
      <dt className="text-ink-3">{uiText("账本名称", "Ledger name")}</dt><dd className="m-0 wrap-anywhere font-bold">{draft.ledger_name}</dd>
      <dt className="text-ink-3">{uiText("开始月份", "First month")}</dt><dd className="m-0 tnum">{draft.start_month}</dd>
      <dt className="text-ink-3">{uiText("记账本位币", "Functional currency")}</dt><dd className="m-0">{draft.functional_currency ?? server.limits.functional_currency}</dd>
    </dl>
    <Section><SectionHead title={uiText("账户", "Accounts")}/>
      {draft.accounts.length || managed.length ? <ul className="mt-2 mb-0 grid list-none gap-2 p-0">{draft.accounts.map(account => {
        const source = catalog.find(channel => channel.id === account.channel)
        const funding = server.account_options.find(item => item.draft_id === account.draft_id)?.funding_targets.find(item => item.ref === account.funding_ref)
        return <li key={account.draft_id} className="flex items-start gap-2.5">
          <ChannelLogo id={account.channel} size={24}/>
          <div className="min-w-0 wrap-anywhere">
            <span className="text-table">{account.label || source?.name || uiText("请核对账户名", "Check account name")}</span>
            {source && !account.label.includes(source.name) && <span className="ml-2 text-min text-ink-3">{source.name}</span>}
            {account.params.tail && <p className="m-0 text-sm text-ink-2">{uiText("尾号", "Ending in")}　{account.params.tail}</p>}
            {account.params.transfer_tail && <p className="m-0 text-sm text-ink-2">{uiText("转账账号尾号", "Transfer account ending in")}　{account.params.transfer_tail}</p>}
            {funding && <p className="m-0 text-sm text-ink-2">{uiText("资金账户", "Funding account")}　{funding.label}</p>}
            {account.opened_on && <p className="m-0 text-sm text-ink-2">{uiText("实际启用日", "Actual start date")}　{account.opened_on}</p>}
          </div>
        </li>
      })}
      {managed.map(account => {
        const selected = account.statement_format
        const format = selected && server.limits.institutions?.find(item =>
          item.provider === selected.provider && item.revision === selected.revision &&
          item.mapping_sha256 === selected.mapping_sha256 && item.product === account.product)
        const label = format && uiText(format.name, format.name_en)
        return <li key={account.draft_id} className="min-w-0 wrap-anywhere text-table">
          <span>{account.name}</span>
          <span className="ml-2 text-ink-2">{account.product === 'credit_card' ? uiText('信用卡', 'Credit card') : uiText('存款账户', 'Deposit account')}</span>
          <span className="ml-2 text-ink-2">{account.currency}</span>
          <p className="m-0 text-ink-2">{uiText('开始记账日', 'Start date')} {account.start_date}</p>
          {account.opened_on && <p className="m-0 text-ink-2">{uiText('实际启用日', 'Actual start date')} {account.opened_on}</p>}
          {selected && <p className="m-0 flex flex-wrap gap-x-2 text-ink-2">
            {label && label !== account.name && <span>{label}</span>}
            {format && <span>{uiText(format.export_name, format.export_name_en)}</span>}
            <span>{uiText('待试读账单', 'Pending statement check')}</span>
          </p>}
        </li>
      })}</ul> : <p className="mt-2 mb-0 text-table">{uiText("无账户", "No accounts")}</p>}
    </Section>
    {(draft.accounts.length > 0 || managed.length > 0) && <Section><SectionHead title={uiText("期初余额", "Opening balance")} meta={managed.length ? undefined : asOf}/>
      <div className="mt-2">{draft.opening_balances.length || managed.length
        ? <BalanceFacts draft={draft} server={server}/> : <span className="text-table">{uiText("未录入", "Not entered")}</span>}</div>
    </Section>}
    <Section><SectionHead title={uiText("会计政策", "Accounting policies")}/><div className="mt-2"><PolicyFacts draft={draft} server={server}/></div>
      <p className="mt-2 mb-0 text-table text-ink-2">{uiText('加密资产计量方式首次结账后锁定', 'Crypto valuation locks after the first close')}</p>
    </Section>
    <StarterRules server={server} compact/>
  </div>
}

export function InitializationPage({ step }: { step: string }) {
  const { t: uiText } = useI18n()
  const form = useInitialization()
  const { server, draft } = form
  const at = Math.max(0, STEPS.findIndex(item => item.key === step))
  const heading = useRef<HTMLHeadingElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const previousStep = useRef(at)
  const navigating = useRef(false)
  const [reached, setReached] = useState(0)
  const [moving, setMoving] = useState(false)
  const [locate, setLocate] = useState(0)
  const issues = [...(form.fieldFailure ? [form.fieldFailure] : []), ...(server?.issues ?? [])]
  useLayoutEffect(() => {
    if (at > reached) {
      navigate(BASE + '/onboarding/' + STEPS[reached]!.key, { replace: true })
      return
    }
    if (previousStep.current !== at) {
      previousStep.current = at
      heading.current?.focus({ preventScroll: true })
    }
  }, [at, reached])
  useEffect(() => {
    if (!locate) return
    const message = panel.current?.querySelector<HTMLElement>('[data-form-error]')
    const target = message?.closest('label')?.control ?? message?.querySelector<HTMLElement>('button') ?? message
    if (target) {
      target.focus({ preventScroll: true })
      scrollElementIntoView(target, { block: 'center' })
    }
  }, [locate])
  useEffect(() => {
    if (server && !server.required) navigate(BASE + '/overview', { replace: true })
  }, [server?.required])

  if (at > reached || form.loading && !server) return <CakeWait />
  if (!server || !draft) return <Banner tone="warn">{form.error || uiText("建账状态不可用。", "Could not load setup status.")} <Button variant="outline" size="sm" onClick={() => void form.reload()}>{uiText("重新读取", "Reload")}</Button></Banner>
  if (server.mode !== 'own' || !server.required) return <CakeWait />

  const recovering = server.status === 'recovery_required'
  const disabled = form.busy || form.loading || moving
  const blocked = disabled || form.conflict || Boolean(form.uncertain)
  const canConfirm = !blocked && !form.saving && !form.dirty && !issues.length && server.allowed_actions.includes('confirm')
  const go = async (index: number) => {
    if (index === at || blocked || navigating.current) return
    navigating.current = true
    setMoving(true)
    try {
      const state = await form.save()
      const firstIssue = index > at ? state.issues.find(issue => issueStep(issue.field) < index) : undefined
      const target = firstIssue ? issueStep(firstIssue.field) : index
      if (firstIssue) setReached(target)
      else setReached(current => Math.max(current, target))
      if (target !== at) navigate(BASE + '/onboarding/' + STEPS[target]!.key)
      if (firstIssue) setLocate(count => count + 1)
    } catch { setLocate(count => count + 1) }
    finally { navigating.current = false; setMoving(false) }
  }

  return <div data-initialization className="grid w-full min-w-0 gap-6 pb-12 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-8">
    {!recovering && <nav aria-label={uiText("建账步骤", "Setup steps")}>
      <ol className="m-0 grid list-none grid-cols-3 gap-1 p-0 lg:sticky lg:top-20 lg:grid-cols-1">
        {STEPS.map((item, index) => <li key={item.key}>
          <button type="button" data-step={item.key} aria-current={index === at ? 'step' : undefined} disabled={blocked || index > reached} onClick={() => void go(index)}
            className={'min-h-10 w-full rounded-input px-2 py-2 text-table transition-colors focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none lg:px-3 lg:text-left ' + (index === at ? 'bg-bg-neutral font-bold text-ink' : 'text-ink-2 enabled:hover:text-forest disabled:text-ink-3')}>
            {uiText(item.label[0], item.label[1])}
          </button>
        </li>)}
      </ol>
    </nav>}
    <div className="min-w-0 lg:col-start-2">
      <div className="mb-6 flex min-h-10 max-w-4xl flex-wrap items-center justify-between gap-3 sm:mb-8">
        <h1 ref={heading} tabIndex={-1} className="m-0 text-stat leading-tight font-bold text-ink outline-none">{recovering ? uiText("建账未完成", "Setup incomplete") : uiText(STEPS[at]!.title[0], STEPS[at]!.title[1])}</h1>
        {!recovering && at === 0 && <Button type="button" variant="link" size="sm" className="px-0" disabled={disabled} onClick={() => navigate(BASE + '/demo-onboarding/accounts')}>{uiText("试用演示账本", "Try the demo ledger")}</Button>}
      </div>
      {form.error && (!form.fieldFailure || form.conflict || form.uncertain || at !== issueStep(form.fieldFailure.field) || !/^(ledger_name|accounts|policy\.|start_month|functional_currency|opening_balances\.|managed_accounts\.\d+\.opening_balance)/.test(form.fieldFailure.field)) && <Banner role="alert" tone="warn" className="mb-4">
        {form.error}{' '}
        {form.conflict
          ? <Button size="sm" variant="outline" onClick={() => void form.reload(true)}>{uiText("载入已保存的草稿", "Load saved draft")}</Button>
          : <Button size="sm" variant="outline" onClick={() => void form.reload()}>{uiText("核对状态", "Check status")}</Button>}
      </Banner>}
      {recovering ? <Button disabled={blocked || !server.allowed_actions.includes('recover')} loading={form.busy} onClick={() => void form.commit(true)}>{uiText("恢复上次建账", "Resume setup")}</Button> : <>
        <form className="max-w-4xl" {...enterSubmits(() => { if (at < 2) void go(at + 1) }, blocked || at === 2)}>
          <div key={at} ref={panel} inert={disabled || undefined} className="animate-in fade-in-0 duration-base ease-soft">
            {at === 0 && <div className="grid gap-8">
              <div className="max-w-md [&_label>span:first-child]:text-body [&_label>span:first-child]:font-bold [&_label>span:first-child]:text-ink"><Field label={uiText("账本名称", "Ledger name")} error={issues.find(issue => issue.field === 'ledger_name')?.detail}>
                <Input value={draft.ledger_name} onChange={event => form.change({ ...draft, ledger_name: event.target.value })}/>
              </Field></div>
              <InitializationAccounts draft={draft} server={server} catalog={form.catalog} issues={issues} disabled={disabled} onChange={form.change}/>
            </div>}
            {at === 1 && <InitializationSettings draft={draft} server={server} issues={issues} onChange={form.change}/>}
            {at === 2 && <><Review draft={draft} server={server} catalog={form.catalog}/>
              {issues.length > 0 && <div className="mt-4 grid gap-2">{issues.map((issue, i) => <Banner key={i}>{issue.detail}{' '}
                <Button type="button" variant="outline" size="sm" disabled={blocked} onClick={() => void go(issueStep(issue.field))}>{uiText("修改", "Edit")}</Button>
              </Banner>)}</div>}
            </>}
          </div>
          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2 sm:mt-12 sm:gap-x-6">
            {at > 0 && <Button type="button" variant="link" size="lg" className="px-0 font-bold" disabled={blocked} onClick={() => void go(at - 1)}>{uiText("上一步", "Back")}</Button>}
            {at < 2
              ? <Button type="submit" size="lg" className="font-bold" disabled={blocked} loading={moving}>{at === 0 ? uiText("保存并继续", "Save and continue") : uiText("下一步", "Next")}</Button>
              : <Button type="button" size="lg" disabled={!canConfirm} loading={form.busy} onClick={() => void form.commit()}>{draft.accounts.length || draft.managed_accounts?.length ? uiText("确认建账", "Create ledger") : uiText("创建空账本", "Create empty ledger")}</Button>}
            {!form.conflict && !form.uncertain && (form.saving || form.dirty || server.status === 'draft') && <span role="status" className="text-table text-ink-2">{form.saving ? uiText("正在保存草稿…", "Saving draft…") : form.dirty ? uiText("未保存", "Unsaved changes") : uiText("草稿已保存", "Draft saved")}</span>}
          </div>
        </form>
      </>}
    </div>
    <Dialog open={Boolean(form.pendingLeave)} onOpenChange={open => { if (!open) form.stay() }}><DialogContent aria-describedby={undefined}>
      <DialogHeader><DialogTitle>{uiText("保存当前草稿？", "Save this draft?")}</DialogTitle></DialogHeader>
      {form.error && <Banner tone="warn">{form.error}</Banner>}
      <DialogFooter><Button variant="outline" disabled={form.saving || form.busy} onClick={form.stay}>{uiText("继续填写", "Keep editing")}</Button>
        <Button variant="outline" disabled={form.saving || form.busy} onClick={form.discardAndLeave}>{uiText("放弃未保存输入", "Discard changes")}</Button>
        <Button loading={form.saving} disabled={form.busy} onClick={() => void form.saveAndLeave()}>{uiText("保存并离开", "Save and leave")}</Button>
      </DialogFooter>
    </DialogContent></Dialog>
  </div>
}
