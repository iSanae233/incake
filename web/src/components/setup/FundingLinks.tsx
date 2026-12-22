import { useEffect, useId, useRef, useState } from 'react'
import { accountsApi } from '../../api/accounts'
import { publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { useViewState } from '../../api/useRead'
import type { FundingTarget, WalletFunding } from '../../api/types'
import { useI18n, type Translate } from '../../i18n'
import { bankCaption } from '../../lib/accountDirectory'
import { focusNavigationAnchor } from '../../lib/scroll'
import { NeutralMark } from '../ChannelIcon'
import { DisclosureRow } from '../Collapse'
import { Section, SectionBody, SectionHead } from '../layout/Section'
import { Button } from '../ui/button'

type Props = { revision: string; refresh: () => Promise<unknown>; target: string | null; disabled?: boolean }
type Mode = 'auto' | 'link' | 'unlink'
type Draft = { basis: string; mode: Mode; selected: string[] }
const identity = ({ account_id, account }: FundingTarget) => JSON.stringify([account_id, account])
const signature = (keys: string[]) => JSON.stringify([...keys].sort())

export function fundingCaption(wallet: WalletFunding, t: Translate) {
  const count = wallet.selected.length
  const available = new Set(wallet.options.map(identity))
  if (wallet.selected.some(option => !available.has(identity(option)))) return t('请重新选择付款账户', 'Choose funding accounts again')
  if (wallet.automatic) return t('自动识别付款账户', 'Match funding accounts automatically')
  return count ? t(`已指定 ${count} 个付款账户`, `${count} funding account${count === 1 ? '' : 's'} selected`)
    : t('不关联付款账户', 'No funding accounts linked')
}

 
export function FundingLinks({ wallets, ...props }: Props & { wallets: WalletFunding[] }) {
  const { t } = useI18n()
  return <Section id="wallet-funding">
    <SectionHead title={t('付款账户', 'Funding accounts')} />
    <SectionBody>
      {wallets.map(wallet => <FundingRow key={wallet.id} wallet={wallet} {...props} />)}
    </SectionBody>
  </Section>
}

export function FundingRow({ wallet, revision, refresh, target, disabled, inline }: Props & {
  wallet: WalletFunding; inline?: boolean
}) {
  const { t } = useI18n()
  const ref = useRef<HTMLButtonElement>(null)
  const group = useId()
  const [draft, setDraft] = useViewState<Draft | null>('wallet-funding:' + wallet.id, null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const pending = useRef(false)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (target === wallet.id) {
      setOpen(true)
      focusNavigationAnchor(ref.current)
    }
  }, [target, wallet.id])

  const linked = wallet.selected.map(identity)
  const basis = JSON.stringify([wallet.automatic, signature(linked)])
  const original: Mode = wallet.automatic ? 'auto' : linked.length ? 'link' : 'unlink'
  const mode = draft?.mode ?? original
  const selected = draft?.selected ?? linked
  const available = new Set(wallet.options.map(identity))
  const canAuto = wallet.can_auto ?? wallet.automatic
  const stale = selected.some(key => !available.has(key))
  const conflict = draft && (draft.basis !== basis || (mode === 'link' && stale) || (mode === 'auto' && !canAuto))
  const blocked = saving || disabled || !revision || Boolean(conflict)
  const ready = draft && (mode !== 'link' || (selected.length > 0 && !stale))
  const update = (nextMode: Mode, keys = selected) => {
    setError('')
    const clean = keys.filter(key => available.has(key))
    const unchanged = nextMode === original && (nextMode !== 'link' || signature(clean) === signature(linked))
    setDraft(unchanged ? null : { mode: nextMode, selected: clean, basis })
  }
  const save = async () => {
    if (pending.current || blocked || !ready) return
    const context = readContext()
    pending.current = true
    setSaving(true)
    setError('')
    try {
      const targets = wallet.options.filter(option => selected.includes(identity(option)))
        .map(({ account_id, account }) => ({ account_id, account }))
      await accountsApi.saveFunding(wallet.id, mode === 'auto' ? null : mode === 'unlink' ? [] : targets, revision)
      if (context !== readContext()) return
      setDraft(null)
      await refresh()
      if (context !== readContext()) return
      setOpen(false)
      if (document.activeElement === document.body || ref.current?.parentElement?.contains(document.activeElement)) {
        ref.current?.focus({ preventScroll: true })
      }
    } catch (err) {
      if (context === readContext()) setError(publicErrorMessage(err, t('未能核实设置，请刷新后检查。', 'Refresh to verify the funding settings.')))
    } finally { pending.current = false; setSaving(false) }
  }
  const options: [Mode, string][] = [
    ['auto', t('自动识别', 'Match automatically')],
    ['link', t('指定付款账户', 'Choose funding accounts')],
    ['unlink', t('不关联付款账户', 'Do not link funding accounts')],
  ]
  const choice = 'flex min-h-10 items-center gap-3 text-table [overflow-wrap:anywhere]'
  const name = t(wallet.name, wallet.name_en || wallet.name)
  return <div data-wallet-funding={wallet.id} data-account-dirty={Boolean(draft) || undefined}>
    <DisclosureRow keepMounted triggerRef={ref} open={open} onOpenChange={setOpen}
      compact={inline} title={inline ? t('设置付款账户', 'Set funding accounts') : name}
      icon={!inline && <NeutralMark text={name} size={38}/>}
      meta={error ? t('请检查付款设置', 'Check funding settings') : draft ? t('未保存', 'Unsaved changes') :
        !inline && fundingCaption(wallet, t)}>
      <div className={`flex min-w-0 max-w-xl flex-col gap-3 py-2 ${inline ? 'px-1' : 'sm:pl-14'}`}>
        <fieldset disabled={blocked} className="m-0 min-w-0 border-0 p-0">
          <legend className={inline ? 'sr-only' : 'mb-1 p-0 text-table font-bold'}>{t('如何识别付款账户？', 'How should payments be matched?')}</legend>
          {options.map(([value, label]) => value === 'auto' && !canAuto ? null : <div key={value}>
            <label className={choice}>
              <input className="size-4 shrink-0 accent-forest" type="radio" name={group} value={value}
                checked={mode === value} onChange={() => update(value)}/>{label}
            </label>
            {value === 'link' && mode === 'link' && <div className="ml-7">
              {wallet.options.map(option => {
                const key = identity(option)
                const caption = bankCaption(option, t)
                const same = wallet.options.filter(item => item.name === option.name)
                const disambiguate = same.some(item => item.account_id === option.account_id && item.account !== option.account)
                return <label key={key} className={choice}>
                  <input type="checkbox" className="size-4 shrink-0 accent-forest" checked={selected.includes(key)}
                    onChange={e => update('link', e.target.checked ? [...selected, key] : selected.filter(id => id !== key))}/>
                  <span className="min-w-0 wrap-anywhere">{option.name}
                    {caption && <span className="ml-2 text-sm text-ink-3">{caption}</span>}
                    {same.length > 1 && <span className="ml-2 text-sm text-ink-3">{option.account_id}{disambiguate && ' ' + option.account}</span>}</span>
                </label>
              })}
              {!wallet.options.length && <p className="m-0 text-sm text-ink-3">{t('请先添加可用的付款账户。', 'Add an eligible funding account first.')}</p>}
            </div>}
          </div>)}
        </fieldset>
        <p className="m-0 text-sm text-ink-3">{mode === 'auto'
          ? t('根据钱包和银行流水核对同一笔付款。', 'Match payments using wallet and bank transactions.')
          : mode === 'link' ? t('只在选中的账户中核对付款，仍需流水吻合。', 'Only match payments with transaction evidence in the selected accounts.')
            : t('不再自动匹配此钱包与其他账户的付款记录。', 'Stop matching this wallet’s payments to other accounts.')}</p>
        {error && <p role="alert" className="m-0 text-sm text-neg">{error}</p>}
        {conflict ? <div className="flex flex-wrap items-center gap-2 text-sm text-warn" role="alert">
          {t('付款账户已变更，请重选。', 'Payment account changed. Choose again.')}
          <Button size="sm" variant="outline" onClick={() => { setDraft(null); setError('') }}>
            {t('放弃修改，载入现有关联', 'Discard changes and reload links')}
          </Button>
        </div> : <div className="flex flex-wrap gap-2">
          <Button size="sm" loading={saving} disabled={blocked || !ready} onClick={() => void save()}>{t('保存', 'Save')}</Button>
          <Button size="sm" variant="outline" disabled={!draft || saving} onClick={() => { setDraft(null); setError('') }}>{t('取消', 'Cancel')}</Button>
        </div>}
      </div>
    </DisclosureRow>
  </div>
}
