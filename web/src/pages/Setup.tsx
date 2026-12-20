import { useI18n } from "../i18n"
import { useEffect, useState, useSyncExternalStore } from 'react'
import { readContext, subscribeReads } from '../api/readCache'
import { AccountLifecycle } from '../components/AccountLifecycle'
import { ReadNotice } from '../components/ReadNotice'
import { ManualCsv } from '../components/ManualCsv'
import { ManagedOpening } from '../components/setup/ManagedOpening'
import { AddAccount } from '../components/setup/AddAccount'
import { Credentials } from '../components/setup/Credentials'
import { FundingLinks, FundingRow, fundingCaption } from '../components/setup/FundingLinks'
import { InstanceFields } from '../components/setup/InstanceFields'
import { instanceNeeds } from '../components/setup/instanceModel'
import { DisclosureRow } from '../components/Collapse'
import { isDirectoryProduct } from '../lib/accountDirectory'
import { focusNavigationAnchor } from '../lib/scroll'
import { SECTION_GAP } from '../components/layout/Section'
import { Button } from '../components/ui/button'
import { Skeleton } from '../components/ui/skeleton'
import { useSetupData } from '../hooks/setup/useSetupData'
import type { RegistryAccount } from '../api/types'
import { BASE, navigate, useQueryParam } from '../router'

function SetupSkeleton() {
  return <div aria-busy="true" className="space-y-3">
    <Skeleton className="h-8 w-24 rounded-pill" />
    {Array.from({ length: 5 }, (_, index) => <Skeleton key={index} className="h-12 w-full" />)}
  </div>
}

export function SetupPage() {
  const ledger = useSyncExternalStore(subscribeReads, readContext)
  return <WorkspaceAccounts key={ledger} />
}

function fieldAnchor() {
  const hash = window.location.hash
  try { return hash.startsWith('#field-') ? decodeURIComponent(hash.slice('#field-'.length)) : null }
  catch { return null }
}

function WorkspaceAccounts() {
  const { t: uiText } = useI18n()
  const requestedAccount = useQueryParam('account')
  const [field, setField] = useState(fieldAnchor)
  useEffect(() => {
    const update = () => setField(fieldAnchor())
    window.addEventListener('popstate', update)
    window.addEventListener('hashchange', update)
    return () => {
      window.removeEventListener('popstate', update)
      window.removeEventListener('hashchange', update)
    }
  }, [])
  const {
    cat, st, tree, bal, setupError, catalogError, balanceError, balanceBusy,
    anchorReady, accountNames, reload, readCatalog, inspectBalances, readBalances,
  } = useSetupData()
  const refresh = () => { void reload() }
  const directory = st?.accounts.find(account => account.id === (requestedAccount ?? field))?.directory
  const owner = directory?.kind === 'member' ? directory.owner_id : null
  const matches = field && !directory ? st?.assets.filter(asset => asset.channel === field) : null
  const requestedField = directory?.kind === 'product' ? field :
    matches?.length === 1 ? matches[0]?.account_id : null
  const targetId = requestedAccount ? owner ?? requestedAccount : requestedField
  useEffect(() => {
    if (!anchorReady || !st) return
    if (location.hash === '#setup-fields' || (matches && matches.length > 1)) {
      focusNavigationAnchor(document.getElementById('setup-fields'))
    }
  }, [anchorReady, matches?.length, field])
  const subject = directory && directory.kind !== 'product' && directory.kind !== 'member'
    ? (requestedAccount ?? field) : null
  useEffect(() => {
    if (subject) navigate(`${BASE}/booking?account=${encodeURIComponent(subject)}`, { replace: true })
    else if (owner && field && !requestedAccount) {
      navigate(`${BASE}/setup?account=${encodeURIComponent(owner)}`, { replace: true })
    }
  }, [subject, owner, field, requestedAccount])
  if (!st) return setupError ? <ReadNotice error={setupError} retry={refresh} /> : <SetupSkeleton />
  const products = new Set(st.accounts.filter(isDirectoryProduct).map(a => a.id))

  const embedded = st.wallet_funding ? products : new Set<string>()
  const wallets = st.wallet_funding ?? []
  const standalone = wallets.filter(wallet => !products.has(wallet.id))
  const fields = { cat: cat ?? [], st, accountNames, onSaved: refresh, anchorReady,
    embedded, disabled: Boolean(setupError) }
  const funding = { revision: st.revision, refresh: reload, target: field, disabled: Boolean(setupError) }
  const accountMeta = (account: RegistryAccount) => {
    const wallet = wallets.find(item => item.id === account.id)
    return wallet && fundingCaption(wallet, uiText)
  }
  const sourceActions = (account: RegistryAccount) => {
    const managed = st.managed_accounts?.accounts.find(row => row.account_id === account.id)
    const wallet = wallets.find(item => item.id === account.id)
    const methods = account.directory?.kind === 'product' ? account.directory.source_methods : []
    const connections = st.credentials.filter(cred => methods.some(method =>
      method.kind === 'online_connection' && method.channel === cred.channel))
    const hasFields = embedded.has(account.id) && st.assets.some(asset => asset.account_id === account.id &&
      cat?.some(channel => channel.id === asset.channel && instanceNeeds(channel).some(field => field.key !== 'funding_account_id')))
    if (!hasFields && !(wallet && st.revision) && (!managed || managed.closed_date) && !connections.length) return null
    return <>
      {hasFields && <InstanceFields {...fields} accountId={account.id} />}
      {wallet && st.revision && <FundingRow {...funding} wallet={wallet} inline />}
      {managed && st.managed_accounts && !managed.closed_date && <div className="flex flex-wrap gap-2">
        <ManagedOpening account={managed} options={st.managed_accounts} onSaved={refresh} />
        <ManualCsv accountId={account.id} onSaved={refresh} disabled={Boolean(setupError)} />
      </div>}
      {connections.map(connection => <Button key={connection.channel} size="sm" variant="outline" onClick={() =>
        navigate(`${BASE}/setup#credentials-${encodeURIComponent(connection.channel)}`)}>
        {uiText('连接设置', 'Connection settings')}{connections.length > 1 && ' ' + connection.name}
      </Button>)}
    </>
  }
  return <div id="setup-fields" tabIndex={-1} className={SECTION_GAP + ' max-w-3xl outline-none'}>
    <ReadNotice error={setupError} retained retry={refresh} />
    <ReadNotice error={catalogError} retained={cat !== null} retry={() => { void readCatalog() }} />
    <AccountLifecycle accounts={st.accounts} groups={st.account_groups} tree={tree?.tree} bal={bal}
      targetId={subject ? null : targetId} sourceActions={sourceActions} accountMeta={accountMeta}
      binding={st.n26_binding} bindingReadBlocked={Boolean(setupError)}
      manageStatements
      action={(cat || st.managed_accounts?.products.length) ? <AddAccount cat={cat ?? []} st={st} onAdded={refresh} /> : null}
      onInspect={inspectBalances}
      balanceNotice={balanceBusy ? <p className="sr-only" role="status">{uiText("正在加载余额…", "Loading balances…")}</p> :
        <ReadNotice error={balanceError} retry={() => { void readBalances() }} />}
      onChanged={refresh} />
    {standalone.length > 0 && st.revision && <FundingLinks {...funding} wallets={standalone} />}
    {cat && <InstanceFields {...fields} />}
    <Credentials st={st} onSaved={reload} anchorReady={anchorReady} />
    <DisclosureRow compact title={uiText('高级建账工具', 'Advanced ledger setup')}>
      <div className="flex flex-wrap gap-3 py-2">
        <Button size="sm" variant="outline" onClick={() => navigate(BASE + '/booking?tab=accounts&from=setup')}>
          {uiText('科目登记', 'Register accounts')}
        </Button>
        <Button size="sm" variant="outline" onClick={() => navigate(BASE + '/booking?tab=opening&from=setup')}>
          {uiText('期初余额调整', 'Adjust opening balances')}
        </Button>
      </div>
    </DisclosureRow>
  </div>
}
