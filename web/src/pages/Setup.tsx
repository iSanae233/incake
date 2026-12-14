import { useI18n } from "../i18n"
import { useEffect, useState, useSyncExternalStore } from 'react'
import { readContext, subscribeReads } from '../api/readCache'
import { AccountLifecycle } from '../components/AccountLifecycle'
import { ReadNotice } from '../components/ReadNotice'
import { ManualCsv } from '../components/ManualCsv'
import { ManagedOpening } from '../components/setup/ManagedOpening'
import { StatementFormats } from '../components/setup/StatementFormats'
import { AddAccount } from '../components/setup/AddAccount'
import { Credentials } from '../components/setup/Credentials'
import { FundingLinks } from '../components/setup/FundingLinks'
import { InstanceFields } from '../components/setup/InstanceFields'
import { instanceNeeds } from '../components/setup/instanceModel'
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
  const targetId = requestedAccount && (owner ?? requestedAccount)
  const subject = directory && directory.kind !== 'product' && directory.kind !== 'member'
    ? (requestedAccount ?? field) : null
  useEffect(() => {
    if (subject) navigate(`${BASE}/booking?account=${encodeURIComponent(subject)}`, { replace: true })
    else if (owner && field && !requestedAccount) {
      navigate(`${BASE}/setup?account=${encodeURIComponent(owner)}`, { replace: true })
    }
  }, [subject, owner, field, requestedAccount])
  if (!st) return setupError ? <ReadNotice error={setupError} retry={refresh} /> : <SetupSkeleton />
  const sourceActions = (account: RegistryAccount) => {
    const managed = st.managed_accounts?.accounts.find(row => row.account_id === account.id)
    const manualActions = managed && st.managed_accounts && !managed.closed_date ? <>
      <ManagedOpening account={managed} options={st.managed_accounts} onSaved={refresh} />
      <ManualCsv accountId={account.id} onSaved={refresh} disabled={Boolean(setupError)} />
    </> : null
    if (account.directory?.kind !== 'product') return manualActions
    const methods = account.directory.source_methods
    const asset = st.assets.find(item => item.account_id === account.id)
    const catalog = cat?.find(channel => channel.id === asset?.channel)
    const fields = catalog && instanceNeeds(catalog).some(f => !st.wallet_funding || f.key !== 'funding_account_id')
      && methods.some(method => method.channel === asset?.channel && method.kind !== 'manual')
    const connection = methods.find(method => method.kind === 'online_connection'
      && st.credentials.some(item => item.channel === method.channel))?.channel
    if (!fields && !connection) return manualActions
    return <div className="flex flex-wrap gap-2">
      {manualActions}
      {fields && <Button size="sm" variant="outline" onClick={() =>
        navigate(`${BASE}/setup#field-${encodeURIComponent(account.id)}`)}>{uiText("账户资料", "Account details")}</Button>}
      {connection && <Button size="sm" variant="outline" onClick={() =>
        navigate(`${BASE}/setup#credentials-${encodeURIComponent(connection)}`)}>{uiText("连接设置", "Connection settings")}</Button>}
    </div>
  }
  return <div className={SECTION_GAP}>
    <ReadNotice error={setupError} retained retry={refresh} />
    <ReadNotice error={catalogError} retained={cat !== null} retry={() => { void readCatalog() }} />
    <AccountLifecycle accounts={st.accounts} groups={st.account_groups} tree={tree?.tree} bal={bal}
      targetId={subject ? null : targetId} sourceActions={sourceActions}
      binding={st.n26_binding} bindingReadBlocked={Boolean(setupError)}
      formatManagement={<StatementFormats mode="manage" onChanged={refresh}/>}
      action={(cat || st.managed_accounts?.products.length) ? <AddAccount cat={cat ?? []} st={st} onAdded={refresh} /> : null}
      onInspect={inspectBalances}
      balanceNotice={balanceBusy ? <p className="m-0 text-sm text-ink-3" role="status">{uiText("正在加载余额…", "Loading balances…")}</p> :
        <ReadNotice error={balanceError} retry={() => { void readBalances() }} />}
      onChanged={refresh} />
    {!!st.wallet_funding?.length && st.revision && <FundingLinks wallets={st.wallet_funding}
      revision={st.revision} refresh={reload} target={field} />}
    {cat && <InstanceFields cat={cat} st={st} accountNames={accountNames} onSaved={refresh} anchorReady={anchorReady} />}
    <Credentials st={st} onSaved={reload} anchorReady={anchorReady} />
  </div>
}
