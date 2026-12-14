import { useEffect, useRef, useState } from 'react'
import { accountsApi } from '../../api/accounts'
import { publicErrorMessage } from '../../api/errors'
import { useViewState } from '../../api/useRead'
import type { FundingTarget, WalletFunding } from '../../api/types'
import { useI18n } from '../../i18n'
import { Section, SectionBody, SectionHead } from '../layout/Section'
import { Button } from '../ui/button'

type Props = { wallets: WalletFunding[]; revision: string; refresh: () => Promise<unknown>; target: string | null }
type Draft = { basis: string; selected: string[] }
const identity = ({ account_id, account }: FundingTarget) => JSON.stringify([account_id, account])
const signature = (keys: string[]) => JSON.stringify([...keys].sort())

export function FundingLinks({ wallets, ...props }: Props) {
  const { t } = useI18n()
  const [saving, setSaving] = useState<string | null>(null)
  return <Section id="wallet-funding">
    <SectionHead title={t('钱包与付款账户', 'Wallet funding accounts')} />
    <SectionBody>
      {wallets.map(wallet => <FundingRow key={wallet.id} wallet={wallet} saving={saving} setSaving={setSaving} {...props} />)}
    </SectionBody>
  </Section>
}

function FundingRow({ wallet, revision, refresh, target, saving, setSaving }: Omit<Props, 'wallets'> & {
  wallet: WalletFunding; saving: string | null; setSaving: (id: string | null) => void
}) {
  const { t } = useI18n()
  const ref = useRef<HTMLDetailsElement>(null)
  const [draft, setDraft] = useViewState<Draft | null>('wallet-funding:' + wallet.id, null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (target === wallet.id && ref.current) {
      ref.current.open = true
      ref.current.scrollIntoView({ block: 'center' })
    }
  }, [target, wallet.id])

  const linked = wallet.selected.map(identity)
  const basis = JSON.stringify([wallet.automatic, signature(linked)])
  const selected = draft?.selected ?? linked
  const available = new Set(wallet.options.map(identity))
  const stale = linked.some(key => !available.has(key))
  const conflict = draft && (draft.basis !== basis || selected.some(key => !available.has(key)))
  const names = wallet.options.filter(option => linked.includes(identity(option))).map(option => option.name)
  const update = (key: string, checked: boolean) => {
    setError('')
    const next = checked ? [...selected.filter(k => available.has(k)), key] : selected.filter(k => k !== key && available.has(k))
    setDraft(signature(next) === signature(linked) ? null : { basis, selected: next })
  }
  const save = async (action: 'link' | 'unlink' | 'auto') => {
    if (saving !== null || conflict) return
    if (action === 'link' && (!draft || !selected.length)) return
    setSaving(wallet.id)
    setError('')
    try {
      const targets = wallet.options.filter(option => selected.includes(identity(option)))
        .map(({ account_id, account }) => ({ account_id, account }))
      await accountsApi.saveFunding(wallet.id, action === 'auto' ? null : action === 'unlink' ? [] : targets, revision)
      setDraft(null)
      if (ref.current) ref.current.open = false
      await refresh()
    } catch (err) {
      setError(publicErrorMessage(err, t('保存失败，请重试。', 'Could not save. Try again.')))
    } finally { setSaving(null) }
  }
  return <details ref={ref} className="py-2" data-wallet-funding={wallet.id}>
    <summary className="cursor-pointer text-sm text-ink">
      <strong>{t(wallet.name, wallet.name_en || wallet.name)}</strong>
      <span className="ml-3 text-ink-3 [overflow-wrap:anywhere]">
        {stale ? t('请重新选择付款账户', 'Choose funding accounts again') :
         wallet.automatic ? t('按流水自动识别', 'Match from statements') :
         names.join(t('、', ', ')) || t('未关联', 'None linked')}
      </span>
      {draft && <span className="ml-3 text-min text-warn">{t('未保存', 'Unsaved')}</span>}
    </summary>
    <div className="ml-4 mt-2 flex flex-col items-start gap-2">
      {wallet.options.map(option => <label key={identity(option)} className="flex min-h-9 items-center gap-2 text-sm">
        <input type="checkbox" disabled={saving === wallet.id || Boolean(conflict)} checked={selected.includes(identity(option))}
          onChange={e => update(identity(option), e.target.checked)}/>
        {option.name}
      </label>)}
      {!wallet.options.length && <p className="text-sm text-ink-3">{t('请先添加可用的资金账户。', 'Add an eligible funding account first.')}</p>}
      {error && <p role="alert" className="text-sm text-neg">{error}</p>}
      {conflict ? <div className="flex flex-wrap items-center gap-2 text-sm text-warn" role="alert">
        {t('付款账户已变化，请核对后重新选择。', 'Funding accounts changed. Review the latest links.')}
        <Button size="sm" variant="outline" onClick={() => { setDraft(null); setError('') }}>
          {t('放弃修改并载入当前关联', 'Discard edits and load current links')}
        </Button>
      </div> : <div className="flex flex-wrap gap-2">
        {!!wallet.options.length && (!draft || selected.length > 0) && <Button size="sm" disabled={!draft || saving !== null}
          onClick={() => void save('link')}>{t('保存关联', 'Save links')}</Button>}
        {((draft && !selected.length) || (!draft && (wallet.automatic || stale))) &&
          <Button size="sm" variant="outline" disabled={saving !== null} onClick={() => void save('unlink')}>
            {wallet.automatic ? t('停用自动识别', 'Turn off automatic matching') : t('解除全部关联', 'Unlink all accounts')}
          </Button>}
        {wallet.can_auto && !wallet.automatic && !draft && <Button size="sm" variant="outline" disabled={saving !== null}
          onClick={() => void save('auto')}>{t('恢复自动识别', 'Match automatically')}</Button>}
        {saving === wallet.id && <span role="status" className="text-sm text-ink-3">{t('正在保存…', 'Saving…')}</span>}
      </div>}
    </div>
  </details>
}
