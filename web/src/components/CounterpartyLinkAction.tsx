import { useRef, useState } from 'react'
import { useRead } from '../api/useRead'
import { requestJson, writeJson } from '../api/transport'
import { publicErrorMessage } from '../api/errors'
import { readContext } from '../api/readCache'
import { toast } from '../lib/notifications'
import { useI18n } from '../i18n'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Field } from './Field'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

const path = '/api/booking/counterparty-link'

interface Candidate {
  account: string
  label: string
}

interface Candidates {
  primary_accounts: Candidate[]
  historical_accounts: Candidate[]
}

interface LinkPreview {
  mode: 'planned' | 'existing'
  primary_label: string
  legacy_label: string
  revision: string
  existing_members: number
}

export function CounterpartyLinkAction({ onChanged }: { onChanged: () => void }) {
  const { t } = useI18n()
  const options = useRead(path, () => requestJson<Candidates>(path))
  const [open, setOpen] = useState(false)
  const receipt = useRef<string | null>(null)
  if (!options.data?.primary_accounts?.length || !options.data?.historical_accounts?.length) return null
  return <>
    <Button type="button" size="sm" variant="outline" onClick={() => {
      if (receipt.current) { toast.close(receipt.current); receipt.current = null }
      setOpen(true)
    }}>
      {t('关联历史往来', 'Link historical counterparty')}
    </Button>
    {open && <LinkDialog candidates={options.data} onClose={() => setOpen(false)}
      onSaved={() => {
        receipt.current = toast.add({ type: 'success', title: t('历史往来已关联', 'Historical counterparty linked') })
        setOpen(false)
        onChanged()
      }} />}
  </>
}

function LinkDialog({ candidates, onClose, onSaved }: {
  candidates: Candidates
  onClose: () => void
  onSaved: () => void
}) {
  const { t } = useI18n()
  const [primary, setPrimary] = useState('')
  const [legacy, setLegacy] = useState('')
  const [preview, setPreview] = useState<LinkPreview | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const change = (setValue: (value: string) => void, value: string | null) => {
    setValue(value ?? '')
    setPreview(null)
    setError('')
  }
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy || !primary || !legacy) return
    const ledger = readContext()
    const fields = { primary_account: primary, legacy_account: legacy }
    setBusy(true)
    setError('')
    try {
      if (!preview) {
        const result = await requestJson<LinkPreview>(path, { method: 'POST', body: JSON.stringify(fields) })
        if (ledger === readContext()) setPreview(result)
      } else if (preview.mode === 'planned') {
        await writeJson(path, { method: 'POST', body: JSON.stringify({ ...fields, preview_revision: preview.revision }) }, 'all')
        if (ledger === readContext()) onSaved()
      }
    } catch (failure) {
      if (ledger === readContext()) {
        setPreview(null)
        setError(publicErrorMessage(failure, t('往来关联未完成，请重新核对。', 'Linking failed. Review the accounts again.')))
      }
    } finally {
      if (ledger === readContext()) setBusy(false)
    }
  }
  return <Dialog open onOpenChange={value => { if (!value && !busy) onClose() }}>
    <DialogContent aria-describedby={undefined} scrollable className="sm:max-w-md">
      <DialogHeader>
        <DialogTitle>{t('关联历史往来', 'Link historical counterparty')}</DialogTitle>
      </DialogHeader>
      <form onSubmit={submit} className="grid gap-4">
        <Field label={t('今后记账用', 'Use for new entries')}>
          <Select value={primary || null} onValueChange={value => { change(setPrimary, value); if (value === legacy) setLegacy('') }} disabled={busy}
            items={candidates.primary_accounts.map(row => ({ value: row.account, label: row.label }))}>
            <SelectTrigger aria-label={t('今后记账用', 'Use for new entries')}><SelectValue placeholder={t('选择往来对象', 'Choose a counterparty')} /></SelectTrigger>
            <SelectContent>{candidates.primary_accounts.map(row => <SelectItem value={row.account} key={row.account}>{row.label}</SelectItem>)}</SelectContent>
          </Select>
        </Field>
        <Field label={t('历史往来', 'Historical counterparty')}>
          <Select value={legacy || null} onValueChange={value => change(setLegacy, value)} disabled={busy}
            items={candidates.historical_accounts.filter(row => row.account !== primary).map(row => ({ value: row.account, label: row.label }))}>
            <SelectTrigger aria-label={t('历史往来', 'Historical counterparty')}><SelectValue placeholder={t('选择历史明细', 'Choose a historical record')} /></SelectTrigger>
            <SelectContent>{candidates.historical_accounts.filter(row => row.account !== primary).map(row => <SelectItem value={row.account} key={row.account}>{row.label}</SelectItem>)}</SelectContent>
          </Select>
        </Field>
        {error && <Banner role="alert" tone="bad">{error}</Banner>}
        {preview?.mode === 'planned' && <p className="m-0 text-sm text-ink-2" role="status">
          {preview.existing_members > 0 && t(`已关联的历史明细将从 ${preview.existing_members} 个增至 ${preview.existing_members + 1} 个。 `,
            `Linked historical records: ${preview.existing_members} → ${preview.existing_members + 1}. `)}
          {t(`此后以「${preview.primary_label}」记账，关联明细的余额按同一人核对。旧凭证保留原记录，已保存的关联没有撤销入口。`,
            `New entries use ${preview.primary_label}. The linked balances are reviewed together. Prior vouchers retain their accounts. A saved link has no undo action.`)}
        </p>}
        {preview?.mode === 'existing' && <p className="m-0 text-sm text-ink-2" role="status">
          {t('这两个明细已关联。', 'These accounts are already linked.')}
        </p>}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t('取消', 'Cancel')}</Button>
          <Button type="submit" loading={busy} disabled={!primary || !legacy || preview?.mode === 'existing'}>
            {preview?.mode === 'planned' ? t('确认同一人并保存', 'Confirm and save the link') : t('核对关联', 'Review link')}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}
