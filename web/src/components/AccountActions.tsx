import { localDate } from "../lib/datePeriod"
import { useI18n, type Translate } from "../i18n"
import { formatSourceAmount, isPostingQuantity } from '../lib/presentation/amount'
import { archiveVersionLabel } from '../lib/archivePresentation'

import { useCallback, useEffect, useState } from 'react'

import { accountsApi } from '../api/accounts'
import { ApiError } from '../api/errors'
import { Banner as Alert } from './layout/Banner'
import {
  ACCOUNT_ACTION_CN, ACCOUNT_NAME_MAX, DELETE_MODE_CN,
  DROP_MODE_CN, WRITE_MODE_CN,
} from '../api/labels'
import type {
  AccountActionCap, AccountCloseResult, AccountPlanRow, CloseAccountResult,
  DeletePlan, DeleteResult, ErasePlan, EraseResult, RegistryAccount,
} from '../api/types'
import { Button } from './ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
  DialogTitle,
} from './ui/dialog'
import { Input } from './ui/input'
import { Field } from './Field'
import { AccountNoteField } from './AccountNoteField'
import { DateInput } from './DateInput'
import { Skeleton } from './ui/skeleton'
import { toast } from '../lib/notifications'
import { isManageableSubject } from '../lib/accountDirectory'
import { enterSubmits } from '../lib/form'
import { Tooltip, TooltipContent, TooltipTrigger } from './ui/tooltip'

export const ACTIONS: AccountActionCap[] =
  ['can_rename', 'can_close', 'can_reopen', 'can_delete']

export type Act = 'rename' | 'close' | 'reopen' | 'delete' | 'erase'

export const ACT_OF: Record<AccountActionCap, Act> = {
  can_rename: 'rename', can_close: 'close',
  can_reopen: 'reopen', can_delete: 'delete',
}

export function KV({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-min text-ink-3">{k}</dt>
      <dd className="m-0 min-w-0 break-words text-min text-ink">{children}</dd>
    </div>
  )
}

function Sec({ title, meta, children }: {
  title: string; meta?: React.ReactNode; children: React.ReactNode
}) {
  return (
    <section>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h4 className="m-0 text-sm font-bold text-ink">{title}</h4>
        {meta && <span className="text-tiny text-ink-3">{meta}</span>}
      </div>
      <div className="mt-1">{children}</div>
    </section>
  )
}

function Snippet({ text }: { text: string }) {
  const { t: uiText } = useI18n()
  return (
    <>
      <pre className="mt-1.5 max-h-56 overflow-auto rounded-input bg-bg-neutral px-3 py-2 text-tiny leading-normal text-ink whitespace-pre">
        {text}
      </pre>
      <Button size="sm" variant="outline" className="mt-1.5"
              onClick={() => navigator.clipboard?.writeText(text)}>
        {uiText("复制这段", "Copy text")}
      </Button>
    </>
  )
}

const codeCls = 'min-w-0 max-w-full whitespace-normal wrap-anywhere rounded-input bg-bg-neutral px-1.5 py-0.5 text-tiny text-ink-2'

export function Acct({ name }: { name: string }) {
  return <code className={codeCls}>{name}</code>
}

function balanceText(b: Record<string, string>, t: Translate) {
  const rows = Object.entries(b)
  if (!rows.length) return '0'
  return rows.map(([ccy, v]) => `${formatSourceAmount(v, ccy, isPostingQuantity(ccy))} ${ccy}`).join(t('、', ', '))
}

export function CapButton({ a, cap, onClick }: {
  a: RegistryAccount; cap: AccountActionCap; onClick: () => void
}) {
  const { t } = useI18n()
  const label = t(ACCOUNT_ACTION_CN[cap], {can_rename: 'Rename', can_close: 'Deactivate', can_reopen: 'Reactivate', can_delete: 'Delete'}[cap])
  const danger = cap === 'can_delete'

  if (a.capabilities[cap]) {
    return (
      <Button size="sm" variant={danger ? 'danger' : 'outline'} onClick={onClick}>
        {label}
      </Button>
    )
  }

  const why = a.capability_reasons?.[cap]

  const grey = (
    <span className="inline-flex">
      <Button size="sm" variant={danger ? 'danger' : 'outline'} disabled>{label}</Button>
    </span>
  )
  if (!why) return grey
  return (
    <Tooltip>
      <TooltipTrigger render={<span className="inline-flex rounded-input focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright" tabIndex={0} aria-label={label+"："+why} />}>{grey}</TooltipTrigger>
      <TooltipContent>{why}</TooltipContent>
    </Tooltip>
  )
}

const CTRL_RE = /[\u0000-\u001f\u007f-\u009f]/

function nameProblem(v: string, t: Translate): string | null {
  if (CTRL_RE.test(v)) return t('名称不能含换行或控制字符。', 'Remove line breaks and control characters.')
  const name = v.trim()
  if (!name) return t('请输入名称。', 'Enter a name.')
  if (name.length > ACCOUNT_NAME_MAX) return t(`名称最多 ${ACCOUNT_NAME_MAX} 字。`, `Up to ${ACCOUNT_NAME_MAX} characters.`)
  return null
}

function RenameDialog({ a, onClose, onDone }: {
  a: RegistryAccount; onClose: () => void; onDone: () => void
}) {
  const { t: uiText } = useI18n()
  const [v, setV] = useState(a.name)
  const [note, setNote] = useState(a.note ?? '')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const nameChanged = v.trim() !== a.name
  const bad = nameChanged ? nameProblem(v, uiText) : null
  const unchanged = !nameChanged && note.trim() === (a.note ?? '')
  const subject = isManageableSubject(a)
  const nameLabel = uiText(subject ? '科目名称' : '账户名称', 'Account name')
  const submit = () => {
    setBusy(true)
    setErr(null)
    accountsApi.updateAccountProfile(a.id, {
      name: nameChanged ? v : undefined,
      note: note.trim() === (a.note ?? '') ? undefined : note,
    })
      .then((r) => {
        toast.add({
          type: 'success', title: uiText('账户资料已更新', 'Account details updated'), description: r.name,
        })
        onDone()
      })
      .catch((e: ApiError) => setErr(e.detail))
      .finally(() => setBusy(false))
  }

  return (
    <Dialog open onOpenChange={(x) => { if (!x && !busy) onClose() }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="wrap-anywhere pr-6">{uiText(`编辑「${a.name}」`, `Edit “${a.name}”`)}</DialogTitle>
        </DialogHeader>

        <form {...enterSubmits(submit, busy || !!bad || unchanged)}
              className="contents">

        {err && <Alert tone="bad">{err}</Alert>}

        <Field label={nameLabel} error={bad ?? undefined}>
          <Input value={v} autoFocus maxLength={ACCOUNT_NAME_MAX + 20}
                 onChange={(e) => setV(e.target.value)} />
        </Field>

        {!subject && <AccountNoteField value={note} onChange={setNote} disabled={busy}/>}
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={onClose}>{uiText("取消", "Cancel")}</Button>
          <Button type="submit" disabled={!!bad || unchanged} loading={busy}>
            {uiText("保存", "Save")}
          </Button>
        </DialogFooter>

        </form>
      </DialogContent>
    </Dialog>
  )
}

function CloseDialog({ a, what, onClose, onDone }: {
  a: RegistryAccount; what: 'close' | 'reopen'
  onClose: () => void; onDone: () => void
}) {
  const { t: uiText } = useI18n()
  const [date, setDate] = useState(() => localDate())
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [res, setRes] = useState<AccountCloseResult | null>(null)

  const stop = what === 'close'
  const n = a.beancount_accounts.length

  const submit = () => {
    setBusy(true)
    setErr(null)
    const call = stop ? accountsApi.accountClose(a.id, date) : accountsApi.accountReopen(a.id)
    call.then(setRes)
      .catch((e: ApiError) => setErr(e.detail))
      .finally(() => setBusy(false))
  }

  return (
    <Dialog open onOpenChange={(x) => { if (!x && !busy) (res ? onDone() : onClose()) }}>
      <DialogContent scrollable showCloseButton={!busy} className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="wrap-anywhere pr-6">
            {res ? uiText('操作结果', 'Result') : stop
              ? uiText(`停用「${a.name}」？`, `Deactivate “${a.name}”?`)
              : uiText(`重新启用「${a.name}」？`, `Reactivate “${a.name}”?`)}
          </DialogTitle>
          {!res && stop && <DialogDescription>{uiText('停用后可重新启用。', 'You can reactivate this account later.')}</DialogDescription>}
        </DialogHeader>

        {err && <Alert tone="bad">{err}</Alert>}

        {res ? (
          <CloseOutcome r={res} stop={stop} />
        ) : (
          <>
            <details>
              <summary className="w-fit cursor-pointer text-sm text-ink-2">{uiText(`涉及 ${n} 个科目`, n === 1 ? '1 affected account' : `${n} affected accounts`)}</summary>
              <div className="mt-2 flex flex-wrap gap-1">
                {n === 1 ? <span className="text-sm text-ink-2 wrap-anywhere">{a.name} {a.currency} {a.id}</span>
                  : a.beancount_accounts.map((x) => <Acct key={x} name={x} />)}
              </div>
            </details>

            {stop && (
              <label className="flex flex-col gap-1.5">
                <span className="text-min text-ink-3">{uiText("停用日", "Deactivation date")}</span>
                <DateInput label={uiText("停用日", "Deactivation date")} value={date} onChange={setDate}/>
                <span className="text-tiny text-ink-3">
                  {uiText("停用日起如有新流水，无法结账。", "New transactions from this date block closing.")}
                </span>
              </label>
            )}
          </>
        )}

        <DialogFooter>
          {res ? (
            <Button variant="secondary" onClick={onDone}>{uiText("知道了", "Got it")}</Button>
          ) : (
            <>
              <Button variant="outline" disabled={busy} onClick={onClose}>{uiText("取消", "Cancel")}</Button>
              <Button variant={stop ? 'danger-solid' : 'default'} disabled={stop && !date} loading={busy} onClick={submit}>
                {stop ? uiText('确认停用', 'Deactivate') : uiText('确认启用', 'Reactivate')}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function CloseOutcome({ r, stop }: { r: AccountCloseResult; stop: boolean }) {
  const { t: uiText } = useI18n()
  const snippets = r.accounts.filter((x) => x.mode === 'snippet')
  return (
    <div className="flex flex-col gap-3">
      {r.mode === 'written' && (
        <Alert tone="ok">
          {stop ? uiText(`已停用「${r.display}」。`, `Deactivated “${r.display}”.`)
            : uiText(`已重新启用「${r.display}」。`, `Reactivated “${r.display}”.`)}
        </Alert>
      )}
      {r.mode === 'unchanged' && (
        <Alert tone="mut">
          {uiText("没有改动。", "Nothing changed.")}
        </Alert>
      )}
      {r.mode === 'snippet' && (
        <Alert tone="warn">
          {uiText("把下面这段贴进", "Paste this into")} <code className={codeCls}>accounts.bean</code>
        </Alert>
      )}

      <Sec title={uiText("逐科目结果", "Results by account")} meta={String(r.accounts.length)}>
        <ul className="m-0 list-none space-y-1 p-0">
          {r.accounts.map((x) => (
            <li key={x.account} className="flex flex-wrap items-baseline gap-2">
              {r.accounts.length === 1 && x.mode !== 'snippet' ? <span>{r.display}</span> : <Acct name={x.account} />}
              <span className="text-min text-ink-2">{uiText(WRITE_MODE_CN[x.mode] ?? x.mode, modeLabel(x.mode))}</span>
              {x.mode !== 'snippet' && x.closed_date && (
                <span className="text-min text-ink-2">{uiText("生效日", "Effective date")} <time dateTime={x.closed_date}>{x.closed_date}</time></span>
              )}
            </li>
          ))}
        </ul>
      </Sec>

      {snippets.map((x) => (
        <Sec key={x.account} title={uiText("要粘贴的科目声明", "Account declarations to paste")} meta={<span className="[overflow-wrap:anywhere]">{x.account}</span>}>
          <Snippet text={x.snippet ?? ''} />
          {x.reason && (
            <p className="mt-1.5 mb-0 text-tiny leading-notes break-words text-ink-3">
              {x.reason}
            </p>
          )}
        </Sec>
      ))}

      {r.warnings.length > 0 && (
        <Alert tone="warn">
          {uiText("这些月份未结账仍有流水：", "Open months with transactions: ")}{r.warnings.join(uiText('、', ', '))}{uiText("。请确认停用日。", ". Confirm the deactivation date.")}
        </Alert>
      )}
    </div>
  )
}

function DeleteWizard({ a, onClose, onDone }: {
  a: RegistryAccount; onClose: () => void; onDone: () => void
}) {
  const { t: uiText } = useI18n()
  const [plan, setPlan] = useState<DeletePlan | null>(null)
  const [res, setRes] = useState<DeleteResult | null>(null)
  const [date, setDate] = useState(() => localDate())
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(() => {
    setPlan(null)
    setRes(null)
    setErr(null)
    accountsApi.accountDeletePlan(a.id).then(setPlan)
      .catch((e: ApiError) => setErr(e.detail))
  }, [a.id])
  useEffect(load, [load])

  const submit = () => {
    if (!plan) return
    setBusy(true)
    setErr(null)
    accountsApi.accountDelete(a.id, plan.token, plan.journal?.date ?? date)
      .then(setRes)
      .catch((e: ApiError) => setErr(e.detail))
      .finally(() => setBusy(false))
  }

  const resume = Boolean(plan?.resumable || plan?.journal)

  return (
    <Dialog open onOpenChange={(x) => { if (!x && !busy) (res ? onDone() : onClose()) }}>
      <DialogContent scrollable showCloseButton={!busy} className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="wrap-anywhere pr-6">
            {res ? uiText('删除结果', 'Deletion results') : resume
              ? uiText(`继续删除「${a.name}」`, `Resume deleting “${a.name}”`)
              : uiText(`删除「${a.name}」？`, `Delete “${a.name}”?`)}
          </DialogTitle>
          {!res && <DialogDescription>{uiText(
            '删除后无法重新启用。保留历史交易、报表和已收账单。',
            'Deleted accounts cannot be reactivated. Past transactions, reports and saved statements are kept.'
          )}</DialogDescription>}
        </DialogHeader>
        <div className="grid min-w-0 gap-4 wrap-anywhere">
          {err && <Alert tone="bad">{err}</Alert>}
          {res ? <DeleteOutcome r={res} owner={a} onRetry={load} />
            : plan ? <PlanView p={plan} owner={a} />
              : !err && (
                <>
                  <Skeleton className="h-4 w-40" />
                  <Skeleton className="h-20 w-full" />
                  <Skeleton className="h-20 w-full" />
                </>
              )}
          {!res && plan?.can_delete && !plan.journal && (
            <label className="flex flex-col gap-1.5 text-min text-ink-3">
              {uiText('删除生效日', 'Deletion date')}
              <DateInput label={uiText('删除生效日', 'Deletion date')} value={date} size="compact" onChange={setDate}/>
            </label>
          )}
        </div>
        <DialogFooter>
          {res ? (
            <Button variant="secondary" onClick={onDone}>{uiText("知道了", "Got it")}</Button>
          ) : (
            <>
              <Button variant="outline" disabled={busy} onClick={onClose}>{uiText("取消", "Cancel")}</Button>
              {!plan && err ? <Button variant="outline" onClick={load}>
                {uiText("重新清点", "Check again")}
              </Button> :
                <Button variant="danger-solid" disabled={!plan?.can_delete || !(plan.journal?.date ?? date)}
                      loading={busy} onClick={submit}>
                {!plan ? uiText("正在清点…", "Checking…")
                  : !plan.can_delete ? uiText("现在还删不了", "Cannot delete yet")
                    : resume ? uiText("继续删除", "Resume deletion") : uiText("确认删除", "Confirm deletion")}
                </Button>}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function modeLabel(mode: string) {
  switch (mode) {
    case 'written': return 'Saved'
    case 'unchanged': return 'Unchanged'
    case 'snippet': return 'Manual update required'
    case 'absent': return 'Already removed'
    case 'manual': return 'Manual removal required'
    case 'drop': return 'Removed'
    case 'forward': return 'History retained'
    default: return mode
  }
}

function PlanView({ p, owner }: { p: DeletePlan; owner: RegistryAccount }) {
  const { t } = useI18n()
  const count = p.accounts.length
  const blocked = p.accounts.filter(row => row.balance_gate && Object.keys(row.balance).length)
  return <>
    {p.journal && <Alert tone="warn">
      <div>{t('上次删除未完成。', 'Deletion incomplete.')}</div>
      <div>{t('生效日', 'Effective date')} {p.journal.date}</div>
      {p.journal.steps.map(step => {
        const account = p.accounts.find(row => step.id === 'account:' + row.account)
        const action = step.id === 'setup' ? t('停止收取账单', 'Stop imports')
          : step.id === 'credentials' ? t('删除连接凭据', 'Remove credentials')
          : step.id === 'register' ? t('移出账户列表', 'Remove from account list')
          : account?.cn_l2 || account?.account || step.what
        return <div key={step.id} className="mt-1 flex flex-wrap gap-x-3 text-min">
          <span>{action}</span>
          <span>{step.state === 'done' ? t('已完成', 'Completed') : step.state === 'failed' ? t('失败', 'Failed') : t('待处理', 'Pending')}</span>
        </div>
      })}
    </Alert>}
    {p.blocked && <Alert tone="bad">
      {blocked.length ? t('先清零以下余额。', 'Clear these balances first.') : p.blocked}
      {blocked.map(row => <div key={row.account} className="mt-1 flex flex-wrap gap-x-3">
        <span>{row.cn_l2 || row.account}</span><span>{balanceText(row.balance, t)}</span>
      </div>)}
    </Alert>}
    {p.instance && <div className="flex flex-wrap gap-x-3 text-sm">
      <span>{p.instance.name}</span>
      {p.instance.tail && <span>{t('尾号', 'Ending in')} {p.instance.tail}</span>}
    </div>}
    {p.unchecks_source && <p className="m-0 text-sm">{t('停止收取这个账户的账单。', 'Statement imports will stop for this account.')}</p>}
    {p.credentials?.present && <p className="m-0 text-sm">{t(
      `同时删除 ${p.credentials.name} 的连接凭据。`, `Also deletes credentials for ${p.credentials.name}.`
    )}</p>}
    {p.instance && !p.credentials?.present && Object.values(p.instance.secrets).some(Boolean) &&
      <p className="m-0 text-sm">{t('同时删除已存的连接信息。', 'Also deletes saved connection details.')}</p>}
    {count > 0 && <details open={count > 1 || !!p.blocked}>
      <summary className="w-fit cursor-pointer text-sm text-ink-2">
        {t(`涉及 ${count} 个科目`, count === 1 ? '1 affected account' : `${count} affected accounts`)}
      </summary>
      <div className="mt-3 grid gap-4">
        {p.accounts.map(row => <PlanRow key={row.account} r={row}
          owner={count === 1 ? owner : undefined}
          duplicate={!row.cn_l2 || p.accounts.some(other => other !== row && other.cn_l2 === row.cn_l2)}/>)}
      </div>
    </details>}
  </>
}

function PlanRow({ r, owner, duplicate }: { r: AccountPlanRow; owner?: RegistryAccount; duplicate: boolean }) {
  const { t } = useI18n()
  return <div className="grid min-w-0 gap-1 text-sm">
    {owner ? <span>{owner.name} {owner.currency} {owner.id}</span> : <>
      {r.cn_l2 && <strong>{r.cn_l2}</strong>}
      {duplicate && <span className="wrap-anywhere text-min text-ink-3">{r.account}</span>}
    </>}
    <div>{r.mode === 'drop' ? t('未使用，删除科目。', 'Unused account. Its declaration will be removed.')
      : t('从生效日起停止记账。', 'Posting stops on the effective date.')}</div>
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
      <KV k={t('余额', 'Balance')}>{balanceText(r.balance, t)}</KV>
      {!!r.entries && <KV k={t('历史笔数', 'Transactions')}>{r.entries}</KV>}
      {!!r.months.length && <KV k={t('涉及月份', 'Months')}>{r.months.join(t('、', ', '))}</KV>}
      {!!r.references.length && <KV k={t('引用', 'References')}>{r.references.join(t('、', ', '))}</KV>}
      {r.closed && <KV k={t('停用日', 'Inactive since')}>{r.closed_date}</KV>}
    </dl>
  </div>
}

function DeleteOutcome({ r, owner, onRetry }: { r: DeleteResult; owner: RegistryAccount; onRetry: () => void }) {
  const { t: uiText } = useI18n()
  return (
    <>
      {r.incomplete ? (
        <Alert tone="warn">
          {uiText("删除未完成，可继续。", "Continue to finish deleting.")}
          <Button size="sm" variant="secondary" className="mt-2" onClick={onRetry}>
            {uiText("核对并继续删除", "Review and resume deletion")}
          </Button>
        </Alert>
      ) : (
        <Alert tone="ok">
          {uiText("已删除，保留历史记录。账户无法重新启用。", "Account deleted permanently. History kept.")}
        </Alert>
      )}

      {r.scope === 'account' && (
        <>
          <Sec title={uiText("账单收取", "Statement imports")}>
            <div className="text-min text-ink-2">
              {r.setup === null
                ? uiText("这一步没有执行。", "This step did not run.")
                : r.setup.removed
                  ? uiText('已停止收取。', 'Imports stopped.')
                  : uiText("没有变化。", "No changes.")}
            </div>
          </Sec>
          <Sec title={uiText("凭据", "Credentials")}>
            <div className="text-min text-ink-2">
              {r.credentials === null
                ? uiText("没有删凭据。", "No credentials removed.")
                : <>{r.credentials.name} {r.credentials.deleted ? uiText('已删除', 'Removed')
                    : r.credentials.present ? uiText('删除失败', 'Removal failed') : uiText('未配置', 'Not configured')}</>}
            </div>
          </Sec>
          <Sec title={uiText("科目变更", "Account changes")} meta={String(r.accounts.length)}>
            {r.accounts.length
              ? (
                <ul className="m-0 list-none space-y-1 p-0">
                  {r.accounts.map((x) => (
                    <li key={x.account} className="flex flex-wrap items-baseline gap-2">
                      <Acct name={x.account} />
                      <span className="text-min text-ink-2">{uiText(DELETE_MODE_CN[x.mode] ?? x.mode, modeLabel(x.mode))}</span>
                      {x.dropped && <span className="text-min text-ink-2">{uiText(DROP_MODE_CN[x.dropped.mode] ?? x.dropped.mode, modeLabel(x.dropped.mode))}</span>}
                      {x.closed && <span className="text-min text-ink-2">{uiText(WRITE_MODE_CN[x.closed.mode] ?? x.closed.mode, modeLabel(x.closed.mode))}</span>}
                      {x.kept_history && <span className="text-min text-ink-2">{uiText('保留历史笔数', 'Transactions retained')} {x.entries ?? 0}</span>}
                    </li>
                  ))}
                </ul>
              )
              : <div className="text-min text-ink-3">{uiText("没有科目落盘成功。", "No account changes were saved.")}</div>}
          </Sec>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-tiny text-ink-3">
            <span>{uiText("登记时间", "Registered")} {r.deleted_at}</span>
            <span>{uiText('历史笔数', 'Past transactions')} {r.entries}</span>
            {r.months.length > 0 && <span>{uiText("涉及月份", "Months affected")} {r.months.join(uiText('、', ', '))}</span>}
          </div>
        </>
      )}

      {r.scope === 'manual' && (
        <Sec title={uiText("这个科目", "This account")} meta={uiText(DELETE_MODE_CN[r.mode] ?? r.mode, modeLabel(r.mode))}>
          <div className="flex flex-wrap items-baseline gap-2">
            {r.dropped?.mode === 'manual' ? <Acct name={r.account} /> : <span>{owner.name} {owner.currency} {owner.id}</span>}
            {r.dropped && <span className="text-min text-ink-2">{uiText(DROP_MODE_CN[r.dropped.mode] ?? r.dropped.mode, modeLabel(r.dropped.mode))}</span>}
            {r.closed && <span className="text-min text-ink-2">{uiText(WRITE_MODE_CN[r.closed.mode] ?? r.closed.mode, modeLabel(r.closed.mode))}</span>}
            {r.kept_history && <span className="text-min text-ink-2">{uiText('保留历史笔数', 'Transactions retained')} {r.entries ?? 0}</span>}
          </div>
          {r.dropped?.mode === 'manual' && (
            <Alert tone="warn">
              {uiText("手写科目声明，请自行删除：", "Remove this manual account declaration yourself")}
              {r.dropped.reason}
            </Alert>
          )}
          <div className="mt-1 text-tiny text-ink-3">
            {r.deleted_at
              ? uiText(`登记时间 ${r.deleted_at}`, `Registered ${r.deleted_at}`)
              : uiText("无登记。", "Not registered.")}
          </div>
        </Sec>
      )}

      {r.scope === 'account' && r.failed?.map((failure, index) => (
        <Alert key={index} tone="bad">{failure.account && <Acct name={failure.account}/>} {failure.detail}</Alert>
      ))}
    </>
  )
}

type Check = Record<string, boolean>

function EraseWizard({ a, onClose, onDone }: {
  a: RegistryAccount; onClose: () => void; onDone: () => void
}) {
  const { t: uiText } = useI18n()
  const [plan, setPlan] = useState<ErasePlan | null>(null)
  const [checks, setChecks] = useState<Check>({})
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [res, setRes] = useState<EraseResult | null>(null)

  const load = useCallback(() => {
    setPlan(null)
    setErr(null)
    setChecks({})
    accountsApi.accountErasePlan(a.id).then(setPlan)
      .catch((e: ApiError) => setErr(e.detail))
  }, [a.id])

  useEffect(load, [load])
  const items = plan ? sections(plan, uiText) : []
  const allChecked = items.length > 0 && items.every((s) => checks[s.key])

  const submit = () => {
    if (!plan) return
    setBusy(true)
    setErr(null)
    accountsApi.accountErase(a.id, plan.token, localDate())
      .then(setRes)
      .catch((e: ApiError) => setErr(e.detail))
      .finally(() => setBusy(false))
  }

  return (
    <Dialog open onOpenChange={(x) => { if (!x && !busy) (res ? onDone() : onClose()) }}>
      <DialogContent scrollable showCloseButton={!busy} className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {res ? uiText("抹除结果", "Deletion results") : uiText(`彻底抹除「${a.name}」？`, `Permanently delete “${a.name}”?`)}
          </DialogTitle>
          {!res && <DialogDescription>{uiText("已出报表将移入回收站，无法在此恢复。", "Issued reports move to the trash. You can’t restore them here.")}</DialogDescription>}
        </DialogHeader>

        <div className="flex max-h-[60vh] flex-col gap-3.5 overflow-x-hidden overflow-y-auto scrollbar-thin pr-0.5">
          {err && <Alert tone="bad">{err}</Alert>}
          {res ? <EraseOutcome r={res} /> : plan ? (
            <>
              {items.map((s) => (
                <label key={s.key} className="flex gap-2.5">
                  <input type="checkbox" className="mt-1 size-4 shrink-0 accent-bright"
                         checked={Boolean(checks[s.key])}
                         onChange={(e) => setChecks((c) => ({ ...c, [s.key]: e.target.checked }))} />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-bold text-ink">{s.title}</span>
                    {s.body && <span className="mt-0.5 block text-min leading-notes text-ink-3">{s.body}</span>}
                    {s.detail && (
                      <pre className="mt-1 max-h-40 overflow-auto rounded-input bg-bg-neutral px-3 py-2 text-tiny leading-normal text-ink-2 whitespace-pre-wrap">
                        {s.detail}
                      </pre>
                    )}
                  </span>
                </label>
              ))}
              <div className="text-tiny leading-notes text-ink-3">
                {uiText("受影响月份标「需重新入账」，需手动处理。仍有引用的科目仅停用。", "Affected months need reposting. Referenced accounts are deactivated and retained.")}
              </div>
            </>
          ) : !err && (
            <>
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-24 w-full" />
            </>
          )}
        </div>

        <DialogFooter>
          {res ? (
            <Button variant="secondary" onClick={onDone}>{uiText("知道了", "Got it")}</Button>
          ) : (
            <>
              <Button variant="outline" disabled={busy} onClick={onClose}>{uiText("取消", "Cancel")}</Button>

              {!plan && err ? <Button variant="outline" onClick={load}>
                {uiText("重新清点", "Check again")}
              </Button> : <Button variant="danger-solid" disabled={!allChecked} loading={busy}
                      onClick={submit}>
                {allChecked ? uiText("确认彻底抹除", "Permanently delete") : uiText("请逐项勾选", "Confirm each item")}
              </Button>}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function sections(p: ErasePlan, t: Translate) {
  const shared = p.channels.flatMap(c => c.shared_accounts)
  const months = p.months.map(m => m.month)
  return [
    {
      key: 'account',
      title: p.closed ? t(`已于 ${p.closed_date} 停用`, `Inactive since ${p.closed_date}`) : t('停用账户，停止接收新流水', 'Deactivate account and stop imports'),
      body: t('保留已入账分录。', 'Posted entries are kept.'),
      detail: p.account + (p.cn_l2 ? ` (${p.cn_l2})` : ''),
    },
    {
      key: 'files',
      title: p.files.length ? t(`删除 ${p.files.length} 份原始账单`, `Delete original statements (${p.files.length})`) : t('无原始账单', 'No original statements'),
      body: p.files.length ? t('重新入账后不再包含这些流水。', 'Reposting excludes these transactions.')
        + (shared.length ? t(`同时移除同一账单中 ${shared.join('、')} 的流水。`, ` This also removes transactions for ${shared.join(', ')} on shared statements.`) : '') : '',
      detail: p.files.map(f => `${f.month}  ${f.name}`).join('\n'),
    },
    {
      key: 'months',
      title: months.length ? t(`${months.length} 个月需重新入账并重出报表`, `Repost and reissue reports for ${months.length} months`) : t('无受影响月份', 'No affected months'),
      body: '',
      detail: months.join(t('、', ', ')),
    },
    {
      key: 'archives',
      title: p.archives.length ? t(`移出 ${p.archives.length} 版已出报表`, `Remove issued reports (${p.archives.length})`) : t('无受影响报表', 'No affected reports'),
      body: '',
      detail: p.archives.map(a => `${a.month}  ${archiveVersionLabel(a.archive)}`).join('\n'),
    },
    {
      key: 'manual',
      title: p.manual_entries.length ? t(`保留 ${p.manual_entries.length} 条手工记录`, `Keep manual entries (${p.manual_entries.length})`) : t('无手工记录', 'No manual entries'),
      body: '',
      detail: p.manual_entries.map(m => `${m.file}:${m.line}  ${m.context || m.text}`).join('\n'),
    },
  ]
}

function EraseOutcome({ r }: { r: EraseResult }) {
  const { t: uiText } = useI18n()
  const stale = r.stale.filter((s) => s.marked).map((s) => s.month)
  const closed: CloseAccountResult = r.closed
  return (
    <>
      <Alert tone="ok">
        <code className={codeCls}>{r.account}</code> {uiText("已移除", "Removed")} {r.files.removed.length} {uiText("份原始账单和", "source statements and")} {r.archives.length} {uiText("版已出报表。", "issued report versions.")}
      </Alert>
      {closed.mode === 'snippet' && (
        <Sec title={uiText("账户尚未停用", "Account is still active")} meta={closed.reason}>
          <div className="text-min leading-notes text-ink-2">
            {uiText("把下面这段贴进", "Paste this into")} <code className={codeCls}>accounts.bean</code>
          </div>
          <Snippet text={closed.snippet ?? ''} />
        </Sec>
      )}
      {r.files.failed.length > 0 && (
        <Alert tone="bad">
          {uiText("有", "Could not remove")} {r.files.failed.length} {uiText("份账单没能删掉：", "statements")}
          {r.files.failed.map((f) => `${f.month}/${f.name}`).join('、')}。
        </Alert>
      )}
      {stale.length > 0 && (
        <Alert tone="warn">
          {uiText("需重新入账并重出报表的月份", "Repost and reissue reports for")} {stale.join(uiText("、", ", "))}
        </Alert>
      )}
      {r.manual_entries.length > 0 && (
        <Alert tone="warn">
          {uiText("另有", "Retained")} {r.manual_entries.length} {uiText("条手工分录保留。", "manual entries.")}
        </Alert>
      )}
    </>
  )
}

export interface ActiveAct { id: string; what: Act }

export function AccountActionDialogs({ a, act, onClose, onDone }: {

  a: RegistryAccount | undefined
  act: ActiveAct | null
  onClose: () => void
  onDone: () => void
}) {
  if (!a || !act) return null
  return (
    <>
      {act.what === 'rename'
        && <RenameDialog a={a} onClose={onClose} onDone={onDone} />}
      {(act.what === 'close' || act.what === 'reopen')
        && <CloseDialog a={a} what={act.what} onClose={onClose} onDone={onDone} />}
      {act.what === 'delete'
        && <DeleteWizard a={a} onClose={onClose} onDone={onDone} />}
      {act.what === 'erase'
        && <EraseWizard a={a} onClose={onClose} onDone={onDone} />}
    </>
  )
}

export function AccountActionButtons({ a, onAct }: {
  a: RegistryAccount; onAct: (what: Act) => void
}) {
  const { t: uiText } = useI18n()
  if (a.deleting) {
    return (
      <Button size="sm" variant="secondary" onClick={() => onAct('delete')}>
        {uiText("继续删除", "Continue deleting")}
      </Button>
    )
  }
  return (
    <>
      {ACTIONS.map((cap) => (
        <CapButton key={cap} a={a} cap={cap} onClick={() => onAct(ACT_OF[cap])} />
      ))}
    </>
  )
}
