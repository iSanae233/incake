import { useEffect, useRef, useState } from 'react'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { transferBridges, type BridgeOptions, type BridgePreview, type BridgeRecord } from '../../api/transferBridges'
import { useI18n } from '../../i18n'
import { enterSubmits } from '../../lib/form'
import type { ReviewWriteGuard } from '../../lib/reviewWriteGuard'
import { signed } from '../../lib/presentation/amount'
import { goCorrection } from '../../lib/correctionUi'
import { Amount } from '../Amount'
import { Field } from '../Field'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '../ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'

export function TransferBridgeAction({month, entryId, disabled, onSave, saveError, registerGuard}: {
  month: string; entryId: string; disabled: boolean; onSave: (preview: BridgePreview) => Promise<boolean>;
  saveError?: string | null; registerGuard: (guard: ReviewWriteGuard | null) => void
}) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const [options, setOptions] = useState<BridgeOptions | null>(null)
  const [other, setOther] = useState<string | null>(null)
  const [account, setAccount] = useState<string | null>(null)
  const [preview, setPreview] = useState<BridgePreview | null>(null)
  const [pending, setPending] = useState<'read' | 'preview' | 'save' | 'register' | null>(null)
  const [creatingAccount, setCreatingAccount] = useState(false)
  const [accountName, setAccountName] = useState('')
  const registrationIntent = useRef<string | null>(null)
  const [error, setError] = useState('')
  const [correction, setCorrection] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const request = useRef<AbortController | null>(null)
  const sending = useRef(false)
  const selectOther = useRef<HTMLButtonElement>(null)
  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => {
    if (!open || !other) return
    registerGuard({
      read: () => sending.current
        ? { kind: 'saving', message: t('正在保存，请稍候。', 'Saving. Please wait.') }
        : { kind: 'dirty', message: t('先保存核对结果或返回原记录。', 'Save the review decisions or return to the original records.') },
      focus: () => selectOther.current?.focus(),
      discard: () => { request.current?.abort(); setOpen(false) },
    })
    return () => registerGuard(null)
  }, [open, other, registerGuard, t, pending])

  const explain = (failure: unknown) => {
    const code = failure instanceof ApiError ? (failure.body as { code?: string } | null)?.code : ''
    setCorrection(code === 'correction_required')
    const english = code === 'correction_required' ? 'This month has been issued. Use a correction.'
      : failure instanceof ApiError && failure.status === 409 ? 'The review or source has changed. Reload and check both records again.'
        : 'Use two available, same-currency movements in this month and a different owned account.'
    setError(t(publicErrorMessage(failure, '暂时无法核对，请重新读取。'), english))
  }
  const read = async () => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setError(''); setCorrection(false); setOptions(null); setOther(null); setAccount(null)
    setPreview(null); setSubmitted(false); setPending('read')
    setCreatingAccount(false); setAccountName(''); registrationIntent.current = null
    try {
      const current = await transferBridges.options(month, entryId, controller.signal)
      if (!controller.signal.aborted) setOptions(current)
    }
    catch (failure) { if (!controller.signal.aborted) explain(failure) }
    finally { if (!controller.signal.aborted) setPending(null) }
  }
  const toggle = (next: boolean) => {
    if (sending.current) return
    setOpen(next)
    if (next) void read()
    else request.current?.abort()
  }
  const opposite = options?.candidates.find(row => row.entry_id === other)
  const target = opposite?.bridge_accounts.find(row => row.account === account)
  const registerAccount = async () => {
    if (!options || !opposite || disabled || pending || sending.current || !accountName.trim()) return
    const controller = new AbortController()
    request.current = controller
    const intent = registrationIntent.current ??= crypto.randomUUID()
    sending.current = true
    setPending('register'); setError('')
    try {
      const created = await transferBridges.registerAccount(month, {
        rev: options.rev, entry_id: entryId, other_entry_id: opposite.entry_id,
        name: accountName.trim(), intent_id: intent,
      })
      const latest = await transferBridges.options(month, entryId, controller.signal)
      if (controller.signal.aborted) return
      if (latest.rev !== created.rev || !latest.candidates.some(row => row.entry_id === opposite.entry_id
          && row.bridge_accounts.some(a => a.account_id === created.account.account_id))) {
        setError(t('账户已登记，两笔记录有更新，请重新读取核对。', 'The account was added. Reload and review both records again.'))
        return
      }
      setOptions(latest); setAccount(created.account.account); setCreatingAccount(false)
      setAccountName(''); registrationIntent.current = null
    } catch (failure) {
      if (!controller.signal.aborted) setError(t(publicErrorMessage(failure, '账户登记结果尚待核实，请重试本次保存。'),
        'Could not verify the account. Retry this save.'))
    } finally {
      sending.current = false
      if (!controller.signal.aborted) setPending(null)
    }
  }
  const submit = async () => {
    if (creatingAccount) { await registerAccount(); return }
    if (!options || !opposite || !target || pending || disabled || sending.current) return
    if (preview) {
      sending.current = true
      setPending('save'); setSubmitted(true); setError('')
      try { if (await onSave(preview)) setOpen(false) }
      finally { sending.current = false; setPending(null) }
      return
    }
    const controller = new AbortController()
    request.current = controller
    setPending('preview'); setError('')
    try {
      const result = await transferBridges.preview(month, {
        rev: options.rev, entry_id: entryId, other_entry_id: opposite.entry_id,
        account_id: target.account_id, account: target.account,
      }, controller.signal)
      if (!controller.signal.aborted) setPreview(result)
    } catch (failure) { if (!controller.signal.aborted) explain(failure) }
    finally { if (!controller.signal.aborted) setPending(null) }
  }
  const recordLabel = (row: BridgeRecord) => `${row.date} ${row.account_name}`
  const sourceName = (row: BridgeRecord) => row.source.split(/[/\\]/).at(-1) ?? row.source
  const otherItems = options?.candidates.map(row => ({value: row.entry_id, label: recordLabel(row)})) ?? []
  const accountItems = opposite?.bridge_accounts.map(row => ({value: row.account, label: row.name})) ?? []
  const saveFailed = submitted && !pending
  const writing = pending === 'save' || pending === 'register'
  const formBlocked = Boolean(pending) || disabled || (creatingAccount ? !accountName.trim() : !target)
  return <Dialog open={open} onOpenChange={toggle}>
    <DialogTrigger render={<Button type="button" size="sm" variant="outline" disabled={disabled} />}>
      {t('经我的另一个账户转账', 'Transfer through another account')}
    </DialogTrigger>
    <DialogContent scrollable showCloseButton={!writing} className="sm:max-w-lg" data-transfer-bridge>
      <DialogHeader className="pr-8">
        <DialogTitle>{t('经我的另一个账户转账', 'Transfer through another account')}</DialogTitle>
        <DialogDescription className="[overflow-wrap:anywhere]">
          {options ? <>
            <span>{recordLabel(options.entry)}{' '}<Amount raw={options.entry.amount} ccy={options.entry.currency} align="none" /></span>
            {options.entry.summary && <span className="block">{options.entry.summary}</span>}
          </> : month}
        </DialogDescription>
      </DialogHeader>
      <form {...enterSubmits(() => void submit(), formBlocked)} className="grid min-w-0 gap-3">
        {pending === 'read' && <p className="m-0" role="status">{t('正在读取本月资金记录…', 'Loading this month’s records…')}</p>}
        {options && (otherItems.length ? <Field label={t('另一笔资金记录', 'Other movement')}>
          <Select items={otherItems} value={other} wrapLabels disabled={writing} onValueChange={value => {
            request.current?.abort(); setPending(null); setError(''); setOther(value); setAccount(null); setPreview(null); setSubmitted(false)
            setCreatingAccount(false); setAccountName(''); registrationIntent.current = null
          }}>
            <SelectTrigger ref={selectOther} className="w-full min-w-0" aria-label={t('另一笔资金记录', 'Other movement')}>
              <SelectValue placeholder={t('选择另一笔', 'Select the other movement')}>
                {opposite && <span className="flex w-full min-w-0 items-center justify-between gap-2">
                  <span className="truncate">{recordLabel(opposite)}</span>
                  <Amount raw={opposite.amount} ccy={opposite.currency} align="none" />
                </span>}
              </SelectValue>
            </SelectTrigger>
            <SelectContent>{options.candidates.map(row => <SelectItem key={row.entry_id} value={row.entry_id}>
              <span className="min-w-0"><span className="block">{recordLabel(row)}{' '}<Amount raw={row.amount} ccy={row.currency} align="none" /></span>
                <span className="block text-min text-ink-3">{row.summary ? `${row.summary}（${sourceName(row)}）` : sourceName(row)}</span></span>
            </SelectItem>)}</SelectContent>
          </Select>
        </Field> : <p className="m-0">{t('本月没有同币种、方向相反的记录可选。', 'There is no opposite movement in the same currency this month.')}</p>)}
        {opposite && (accountItems.length ? <Field label={t('本人中转账户', 'Your intermediary account')}>
          <Select items={accountItems} value={account} wrapLabels disabled={writing || creatingAccount} onValueChange={value => {
            request.current?.abort(); setPending(null); setError(''); setAccount(value); setPreview(null); setSubmitted(false)
          }}>
            <SelectTrigger className="w-full min-w-0" aria-label={t('本人中转账户', 'Your intermediary account')}>
              <SelectValue placeholder={t('选择已有账户', 'Select an existing account')} />
            </SelectTrigger>
            <SelectContent>{accountItems.map(row => <SelectItem key={row.value} value={row.value}>{row.label}</SelectItem>)}</SelectContent>
          </Select>
        </Field> : null)}
        {opposite && !creatingAccount && !preview && <Button type="button" size="sm" variant="outline"
            className="justify-self-start" disabled={writing || disabled} onClick={() => {
              setCreatingAccount(true); setError('')
            }}>
          {t('登记手工银行账户', 'Add a manually tracked bank account')}
        </Button>}
        {opposite && creatingAccount && <div className="space-y-2">
          <Field label={t('中转账户名称', 'Intermediary account name')}>
            <Input aria-label={t('中转账户名称', 'Intermediary account name')} autoFocus maxLength={60} value={accountName}
              disabled={writing} onChange={event => {
                setAccountName(event.target.value); registrationIntent.current = null; setError('')
              }} />
          </Field>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-min text-ink-3">
            <span>{t('币种', 'Currency')} {opposite.currency}</span>
            <Button type="button" size="sm" variant="outline" disabled={writing} onClick={() => {
              setCreatingAccount(false); setAccountName(''); registrationIntent.current = null; setError('')
            }}>{t('返回账户选择', 'Back to account selection')}</Button>
          </div>
        </div>}
        {preview && <div className="space-y-2 [overflow-wrap:anywhere]" aria-live="polite">
          <ul className="m-0 list-none space-y-2 p-0">{preview.movements.map((row, index) => <li key={index}
              className="flex items-end justify-between gap-3">
            <span><time className="block text-min text-ink-3 tnum">{row.date}</time>{row.from_name} → {row.to_name}</span>
            <Amount raw={row.amount} ccy={preview.currency} align="none" />
          </li>)}</ul>
          <p className="m-0">{preview.bridge.name}{' '}{t('本次净变动', 'net change')}{' '}
            <Amount raw={preview.net_change} ccy={preview.currency} format={signed} align="none" />
          </p>
          {preview.opening_balance !== null && preview.resulting_balance !== null && <p className="m-0">
            {t('已知期初', 'Known opening')}{' '}<Amount raw={preview.opening_balance} ccy={preview.currency} align="none" />
            {' → '}{t('仅计这两笔后的余额', 'balance after these two movements')}{' '}
            <Amount raw={preview.resulting_balance} ccy={preview.currency} align="none" />
          </p>}
        </div>}
        {(error || saveFailed) && <div className="space-y-1" role="alert">
          <p className="m-0 text-neg">{error || t(saveError || '暂未核实保存结果。', 'The save could not be confirmed. Retry the same save or reload to check both records.')}</p>
          {correction ? <Button type="button" size="sm" variant="outline" onClick={() => goCorrection()}>
            {t('打开更正记录', 'Open corrections')}
          </Button> : <Button type="button" size="sm" variant="outline" onClick={() => void read()}>{t('重新读取', 'Reload')}</Button>}
        </div>}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={writing} onClick={() => toggle(false)}>
            {opposite ? t('不关联，保留原记录', 'Leave both records unchanged') : t('返回核对', 'Back to review')}
          </Button>
          {otherItems.length > 0 && <Button type="submit" disabled={formBlocked} loading={pending !== null && pending !== 'read'}>
            {creatingAccount ? t('登记账户', 'Add account')
              : preview ? t('保存核对结果', 'Save review decisions') : t('预览两笔转账', 'Preview both transfers')}
          </Button>}
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}
