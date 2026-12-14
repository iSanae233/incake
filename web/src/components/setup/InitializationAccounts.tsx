import { useI18n } from "../../i18n"
import { useId, useLayoutEffect, useRef, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import type { InitAccount, InitDraft, Initialization } from '../../api/initializationTypes'
import type { CatalogChannel } from '../../api/types'
import { enterSubmits, formErrorAttrs } from '../../lib/form'
import { scrollElementIntoView } from '../../lib/scroll'
import { ChannelLogo } from '../ChannelLogo'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { Section, SectionBody, SectionHead } from '../layout/Section'
import { Button } from '../ui/button'
import { Dialog, DialogTrigger, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../ui/dialog'
import { availableInstitutions, InstitutionPicker } from './InstitutionPicker'
import { useOtherAccount, managedReady, ManagedAccountFields, type ManagedValues } from './ManagedAccountFields'
import { Input } from '../ui/input'
import { DateInput } from '../DateInput'
import { fieldLabel, instanceNeeds } from './instanceModel'

type Issue = Initialization['issues'][number]
type AccountOption = Initialization['account_options'][number]
type ChangeDraft = (update: (draft: InitDraft) => InitDraft) => void

function AccountProblems({ issues }: { issues: Issue[] }) {
  return issues.filter((issue, index) => issues.findIndex(other => other.field === issue.field) === index)
    .map(({ field, detail }) => <p key={field} {...formErrorAttrs} tabIndex={-1}
    className="m-0 text-sm text-neg">{detail}</p>)
}

function AccountRow({ account, index, source, option, siblings, issues, editable, disabled, update, remove }: {
  account: InitAccount
  index: number
  source: CatalogChannel | undefined
  option: AccountOption | undefined
  siblings: InitAccount[]
  issues: Issue[]
  editable: boolean
  disabled: boolean
  update: (patch: Partial<InitAccount>) => void
  remove: () => void
}) {
  const { t: uiText } = useI18n()
  const heading = useId()
  const dateDetails = useRef<HTMLDetailsElement>(null)
  const needs = source ? instanceNeeds(source) : []
  const fields = needs.filter(field => !field.secret &&
    !['funding_account_id', 'funding_sub_account', 'opened_on', 'label', 'slot'].includes(field.key))
  const funding = option?.funding_targets ?? []
  const fundingLabel = funding.find(target => target.ref === account.funding_ref)?.label
  const showFunding = option?.funding_required || funding.length > 0 || needs.some(field => field.key === 'funding_account_id')
    || Boolean(account.funding_ref)
  const slots = source?.slots ?? []
  const slotLabel = slots.find(slot => slot.key === account.params.slot)?.name
  const sourceLabel = source?.name ?? '来源待核对'
  const headingText = editable ? sourceLabel : account.label || sourceLabel
  const fieldError = (key: string) => issues.find(issue => issue.field === key || issue.field === 'params.' + key)?.detail
  const dateError = fieldError('opened_on')
  useLayoutEffect(() => {
    if (dateError && dateDetails.current) dateDetails.current.open = true
  }, [dateError])

  const updateParam = (key: string, value: string) => update({ params: { ...account.params, [key]: value } })
  const readOnlyDetails = [
    ...(slotLabel ? [{ label: '账户位置', value: slotLabel }] : []),
    ...fields.filter(field => account.params[field.key]).map(field => ({ label: field.label, value: account.params[field.key]! })),
    ...(fundingLabel ? [{ label: '资金账户', value: fundingLabel }] : []),
    ...(account.opened_on ? [{ label: '实际启用日', value: account.opened_on }] : []),
  ]
  const editableFields = new Set(['label', 'opened_on', ...fields.map(field => field.key)])
  if (showFunding) editableFields.add('funding_ref')
  if (source?.instance_mode === 'fixed_slots') editableFields.add('slot')

  return (
    <div role="group" aria-labelledby={heading} data-init-account={account.draft_id} className="min-w-0 space-y-3">
      <div className="flex min-h-9 items-center gap-3">
        <ChannelLogo id={account.channel}/>
        <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          <h3 id={heading} className="m-0 text-body font-bold">{headingText}</h3>
          {!editable && source && sourceLabel !== headingText && <p className="m-0 text-min text-ink-3">{sourceLabel}</p>}
        </div>
        {editable && <Button type="button" variant="ghost" size="icon"
          aria-label={'移除第 ' + (index + 1) + ' 个账户（' + (account.label || sourceLabel) + '）'}
          disabled={disabled} onClick={remove}><Trash2 aria-hidden="true"/></Button>}
      </div>
      <AccountProblems issues={editable
        ? issues.filter(issue => !editableFields.has(issue.field.replace(/^params\./, '')))
        : issues}/>
      {editable ? <>
        <div className="grid gap-x-5 gap-y-3 sm:grid-cols-2">
          {source?.instance_mode === 'fixed_slots' && <Field label={uiText("账户位置", "Account location")} error={fieldError('slot')}>
            <FilterSelect size="default" className="w-full" label={uiText("账户位置", "Account location")}
              value={slotLabel ? account.params.slot! : ''} placeholder={uiText("选择账户位置", "Select account location")} disabled={disabled}
              items={slots.filter(slot => !siblings.some(row => row.draft_id !== account.draft_id &&
                row.channel === account.channel && row.params.slot === slot.key))
                .map(slot => ({ value: slot.key, label: slot.name }))}
              onChange={slot => updateParam('slot', slot)}/>
          </Field>}
          {fields.map(field => <Field key={field.key} label={fieldLabel(field)} hint={field.hint} error={fieldError(field.key)}>
            <Input autoComplete="off" spellCheck={false} value={account.params[field.key] ?? ''}
              data-init-required={!field.optional || undefined} aria-required={!field.optional || undefined}
              placeholder={field.placeholder} disabled={disabled} onChange={event => updateParam(field.key, event.target.value)}/>
          </Field>)}
          <Field label={uiText("账户名称", "Account name")} error={fieldError('label')}>
            <Input data-init-name placeholder={source?.name} autoComplete="off" aria-required
              value={account.label} disabled={disabled} onChange={event => update({ label: event.target.value })}/>
          </Field>
          {showFunding && <Field label={option?.funding_required ? uiText("资金账户", "Funding account") : uiText("资金账户（选填）", "Funding account (optional)")}
            hint={!funding.length && !account.funding_ref ? uiText("请先添加扣款账户。", "Add a funding account first.") : undefined}
            error={fieldError('funding_ref')}>
            <FilterSelect size="default" className="w-full" label={option?.funding_required ? uiText("资金账户", "Funding account") : uiText("资金账户（选填）", "Funding account (optional)")}
              wrapLabels value={account.funding_ref ?? ''} disabled={disabled || (!funding.length && !account.funding_ref)}
              placeholder={option?.funding_required ? uiText("选择资金账户", "Select funding account") : uiText("稍后设置", "Set up later")}
              items={[
                ...funding.map(target => ({ value: target.ref, label: target.label })),
                ...(account.funding_ref && !fundingLabel ? [{ value: account.funding_ref, label: '原选择已不可用' }] : []),
              ]}
              onChange={funding_ref => update({ funding_ref: funding_ref || null })}/>
          </Field>}
        </div>
        <details ref={dateDetails}>
          <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-3 focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright">
            {account.opened_on ? uiText('实际启用日 ', 'Start date ') + account.opened_on : uiText("实际启用日（选填）", "Start date (optional)")}
          </summary>
          <div className="mt-2 max-w-xs">
            <Field label={uiText("实际启用日", "Actual start date")} labelHidden error={dateError}>
              <DateInput label={uiText("实际启用日", "Actual start date")} value={account.opened_on ?? ''} disabled={disabled} clearable
                onChange={date => update({ opened_on: date || null })}/>
            </Field>
          </div>
        </details>
      </> : readOnlyDetails.length > 0 && <dl className="m-0 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {readOnlyDetails.map(({ label, value }) => <div key={label} className="flex min-w-0 flex-wrap gap-x-2 [overflow-wrap:anywhere]">
          <dt className="text-ink-3">{label}</dt><dd className="m-0">{value}</dd>
        </div>)}
      </dl>}
    </div>
  )
}

export function InitializationAccounts({ draft, server, catalog, issues, disabled, onChange }: {
  draft: InitDraft
  server: Initialization
  catalog: CatalogChannel[]
  issues: Issue[]
  disabled: boolean
  onChange: ChangeDraft
}) {
  const { t: uiText } = useI18n()
  const editable = server.limits.accounts_editable
  const staleList = !editable && issues.some(issue => issue.code === 'existing_accounts_readonly')
  const accounts = staleList ? server.defaults.accounts : draft.accounts
  const choices = availableInstitutions(editable ? catalog : [],
    draft.accounts.map(row => ({ channel: row.channel, slot: row.params.slot })))
  const managed = (staleList ? server.defaults : draft).managed_accounts ?? []
  const savedManaged = (server.draft ?? server.defaults).managed_accounts ?? []
  const capabilities = { institutions: server.limits.institutions, products: server.limits.managed_products ?? [], currencies: server.limits.currencies }
  const allowOther = capabilities.products.length > 0 && capabilities.currencies.length > 0
  const [open, setOpen] = useState(false)
  const start = draft.start_month ? draft.start_month + '-01' : ''
  const other = useOtherAccount(start)
  const { manual, setManual } = other
  const close = () => { setOpen(false); other.reset() }
  const saveOther = () => {
    if (!manual?.product || disabled || !editable || !managedReady(manual, capabilities)) return
    const draft_id = crypto.randomUUID()
    added.current = draft_id
    const account = { ...manual, draft_id, product: manual.product, name: manual.name.trim() }
    onChange(value => ({ ...value, managed_accounts: [...(value.managed_accounts ?? []), account] }))
    close()
  }
  const groupIssues = issues.filter(issue => /^(?:accounts|managed_accounts)(?:$|\.(?!\d+(?:\.|$)))/.test(issue.field))
  const bodyRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const added = useRef<string | null>(null)
  const afterRemoval = useRef<string | null>(null)
  const savedAccounts = (server.draft ?? server.defaults).accounts

  const accountInput = (id: string) => {
    const row = id ? bodyRef.current?.querySelector('[data-init-account="' + id + '"]') : null
    return [...(row?.querySelectorAll<HTMLInputElement>('[data-init-required]') ?? [])].find(field => !field.value.trim())
      ?? row?.querySelector<HTMLElement>('[data-init-name]')
  }
  useLayoutEffect(() => {
    if (afterRemoval.current === null) return
    const target = accountInput(afterRemoval.current) ?? triggerRef.current
    afterRemoval.current = null
    scrollElementIntoView(target, { block: 'nearest' })
    target?.focus({ preventScroll: true })
  }, [draft.accounts, draft.managed_accounts])

  const add = (source: CatalogChannel, baseLabel: string, slot?: string) => {
    let label = baseLabel
    for (let n = 2; draft.accounts.some(row => row.label.trim() === label); n++) label = baseLabel + ' ' + n
    const draft_id = crypto.randomUUID()
    added.current = draft_id
    onChange(value => ({ ...value, accounts: [...value.accounts, {
      draft_id, channel: source.id, label, params: slot ? { slot } : {}, opened_on: null,
    }] }))
  }
  const remove = (id: string, index: number) => {
    afterRemoval.current = (draft.accounts[index + 1] ?? draft.accounts[index - 1])?.draft_id ?? ''
    onChange(value => ({
      ...value, accounts: value.accounts.filter(row => row.draft_id !== id),
      opening_balances: value.opening_balances.filter(row => row.draft_id !== id),
    }))
  }

  return (
    <Section>
      <SectionHead title={uiText("账户", "Accounts")} meta={editable ? uiText("选填", "Optional") : undefined}>
        {editable && <Dialog open={open} onOpenChange={next => next ? setOpen(true) : close()}>
          <DialogTrigger render={<Button ref={triggerRef} type="button" size="compact" variant="outline"
            disabled={disabled || (!choices.length && !allowOther)}/>}>
            <Plus aria-hidden="true"/>{uiText("添加账户", "Add account")}
          </DialogTrigger>
          <DialogContent aria-describedby={undefined} scrollable className="sm:max-w-md" finalFocus={() => {
            if (!added.current) return true
            const target = accountInput(added.current)
            added.current = null
            scrollElementIntoView(target, { block: 'nearest' })
            return target ?? true
          }}>
            <DialogHeader><DialogTitle>{uiText("添加账户", "Add account")}</DialogTitle></DialogHeader>
            {manual ? <form className="grid gap-4" {...enterSubmits(saveOther, disabled || !managedReady(manual, capabilities))}>
              <ManagedAccountFields options={other.picked ? { ...capabilities, institutions: [other.picked] } : capabilities} value={manual} disabled={disabled} minDate={start}
                onChange={setManual}/>
              <DialogFooter className="flex-row flex-wrap justify-end">
                <Button type="button" variant="link" onClick={other.back}>{uiText('返回', 'Back')}</Button>
                <Button type="button" variant="outline" onClick={close}>{uiText('取消', 'Cancel')}</Button>
                <Button type="submit" disabled={disabled || !managedReady(manual, capabilities)}>{uiText('添加', 'Add')}</Button>
              </DialogFooter>
            </form> : <InstitutionPicker choices={choices} disabled={disabled}
              onSelect={item => {
                if (!item || disabled) return
                add(item.channel, item.name, item.slot)
                close()
              }}
              institutions={capabilities.institutions} onFormat={allowOther ? other.chooseFormat : undefined}
              onOther={allowOther ? other.choose : undefined}/>}
          </DialogContent>
        </Dialog>}
      </SectionHead>
      <SectionBody>
        <div ref={bodyRef} className="space-y-5">
          <AccountProblems issues={groupIssues}/>
          {staleList && <Button type="button" variant="outline" size="sm" disabled={disabled}
            onClick={() => onChange(old => ({ ...old, accounts: server.defaults.accounts, managed_accounts: server.defaults.managed_accounts }))}>{uiText("采用当前账本的账户", "Use accounts from this ledger")}</Button>}
          {!editable && !staleList && (accounts.length > 0 || managed.length > 0) && <p className="m-0 text-sm text-ink-3">{uiText("沿用已有账户，建账完成后可在「账户」管理。", "Existing accounts will be available under Accounts after setup.")}</p>}
          {managed.map((account, index) => {
            const savedIndex = savedManaged.findIndex(item => item.draft_id === account.draft_id)
            const problems = issues.flatMap(issue => {
              const prefix = 'managed_accounts.' + (server.issues.includes(issue) ? savedIndex : index)
              if (issue.field === prefix) return [{ ...issue, field: '' }]
              return issue.field.startsWith(prefix + '.') ? [{ ...issue, field: issue.field.slice(prefix.length + 1) }] : []
            })
            const id = account.draft_id
            const update = (next: ManagedValues) => {
              if (!next.product) return
              const entry = { ...next, product: next.product, draft_id: id }
              onChange(value => ({ ...value, managed_accounts: value.managed_accounts?.map(row => row.draft_id === id ? entry : row) }))
            }
            const title = account.product === 'credit_card' ? uiText('信用卡', 'Credit card') : uiText('存款账户', 'Deposit account')
            return <div key={id} role="group" aria-label={account.name || title} data-init-account={id} className="min-w-0 space-y-3">
              <div className="flex min-h-9 items-center gap-3">
                <h3 className="m-0 min-w-0 flex-1 wrap-anywhere text-body font-bold">{account.name || title}</h3>
                {editable && <Button type="button" variant="ghost" size="icon" disabled={disabled}
                  aria-label={uiText('移除账户 ', 'Remove account ') + (account.name || title)}
                  onClick={() => {
                    afterRemoval.current = (managed[index + 1] ?? managed[index - 1] ?? accounts[0])?.draft_id ?? ''
                    onChange(value => ({ ...value, managed_accounts: value.managed_accounts?.filter(row => row.draft_id !== id) }))
                  }}><Trash2 aria-hidden="true"/></Button>}
              </div>
              <AccountProblems issues={editable ? problems.filter(issue =>
                !['name', 'product', 'currency', 'start_date', 'opening_balance', 'statement_format'].includes(issue.field)) : problems}/>
              {editable ? <ManagedAccountFields value={account} options={capabilities} disabled={disabled}
                minDate={start} error={key => problems.find(issue => issue.field === key)?.detail} onChange={update}/>
                : <p className="m-0 text-sm text-ink-3">{[title, account.currency, account.start_date].join(' ')}</p>}
            </div>
          })}
          {accounts.map((account, index) => {
            const savedIndex = savedAccounts.findIndex(row => row.draft_id === account.draft_id)
            const rowIssues = issues.flatMap(issue => {
              const prefix = 'accounts.' + (server.issues.includes(issue) ? savedIndex : index)
              if (issue.field === prefix) return [{ ...issue, field: '' }]
              return issue.field.startsWith(prefix + '.') ? [{ ...issue, field: issue.field.slice(prefix.length + 1) }] : []
            })
            return <AccountRow key={account.draft_id} account={account} index={index}
              source={catalog.find(channel => channel.id === account.channel)}
              option={server.account_options.find(row => row.draft_id === account.draft_id)}
              siblings={draft.accounts} issues={rowIssues} editable={editable} disabled={disabled}
              update={patch => onChange(value => ({ ...value, accounts: value.accounts.map(row => row.draft_id === account.draft_id ? { ...row, ...patch } : row) }))}
              remove={() => remove(account.draft_id, index)}/>
          })}
        </div>
      </SectionBody>
    </Section>
  )
}
