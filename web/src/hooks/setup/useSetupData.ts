import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { accountsApi, type AccountSetupState } from '../../api/accounts'
import { publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { useReadRefresh } from '../../api/useRead'
import { initializationState, isReadyAccountInitialization } from '../../api/initialization'
import { initializationHref } from '../../lib/initializationUi'
import { navigate } from '../../router'
import type { CatalogChannel, AccountsTree, BalancesResp, TreeNode } from '../../api/types'

function buildAccountNames(tree: TreeNode[]): Record<string, string> {
  const names: Record<string, string> = {}
  const visit = (nodes: TreeNode[], parents: string[]) => {
    for (const node of nodes) {
      const path = node.label && node.label !== parents.at(-1) ? [...parents, node.label] : parents
      if (node.account) names[node.account] = path.join(' ')
      if (node.children) visit(node.children, path)
    }
  }
  visit(tree, [])
  return names
}

export function useSetupData() {
  const [cat, setCat] = useState<CatalogChannel[] | null>(null)
  const [st, setSt] = useState<AccountSetupState | null>(null)
  const [tree, setTree] = useState<AccountsTree | null>(null)
  const [bal, setBal] = useState<BalancesResp | null>(null)
  const [setupError, setSetupError] = useState<string | null>(null)
  const [catalogError, setCatalogError] = useState<string | null>(null)
  const [balanceError, setBalanceError] = useState<string | null>(null)
  const [balanceBusy, setBalanceBusy] = useState(false)
  const [layoutReady, setLayoutReady] = useState(false)
  const [catalogReady, setCatalogReady] = useState(false)
  const balanceRequested = useRef(false)
  const mounted = useRef(true)
  const sequence = useRef(0)
  const catalogSequence = useRef(0)
  const balanceSequence = useRef(0)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      sequence.current++
      catalogSequence.current++
      balanceSequence.current++
    }
  }, [])

  const readBalances = useCallback(async () => {
    const ticket = ++balanceSequence.current, context = readContext()
    const current = () => mounted.current && ticket === balanceSequence.current && context === readContext()
    setBal(null)
    setBalanceBusy(true)
    setBalanceError(null)
    try {
      const response = await accountsApi.balances()
      if (current()) setBal(response)
    } catch (error) {
      if (current()) setBalanceError(publicErrorMessage(error, '无法读取余额，请重试。'))
    } finally {
      if (current()) setBalanceBusy(false)
    }
  }, [])

  const inspectBalances = useCallback(() => {
    if (balanceRequested.current) return
    balanceRequested.current = true
    void readBalances()
  }, [readBalances])

  const reload = useCallback(() => {
    const ticket = ++sequence.current, context = readContext()
    const current = () => mounted.current && ticket === sequence.current && context === readContext()
    setLayoutReady(false)
    if (balanceRequested.current) void readBalances()
    const setup = accountsApi.accountSetup().then(response => {
      if (!current()) return
      const init = response.initialization
      if (!isReadyAccountInitialization(init)) {
        const full = initializationState(init)
        if (full.required) {
          navigate(initializationHref(full.next_action))
          return
        }
      }
      const banks = new Map(response.accounts.map(row => [row.id, row.bank]))
      const withBank = <T extends { account_id: string }>(item: T) =>
        ({ ...item, bank: banks.get(item.account_id) })
      setSt({
        ...response,
        funding_accounts: response.funding_accounts?.map(withBank),
        wallet_funding: response.wallet_funding?.map(wallet => ({ ...wallet, options: wallet.options.map(withBank) })),
      })
      setSetupError(null)
    }).catch(error => {
      if (current()) setSetupError(publicErrorMessage(error, '无法读取账户，请重试。'))
    })
    const hierarchy = accountsApi.accountsTree().then(response => {
      if (current()) setTree(response)
    }).catch(() => {

    })
    return Promise.all([setup, hierarchy]).finally(() => {
      if (current()) setLayoutReady(true)
    })
  }, [readBalances])

  const readCatalog = useCallback(async () => {
    const ticket = ++catalogSequence.current, context = readContext()
    const current = () => mounted.current && ticket === catalogSequence.current && context === readContext()
    setCatalogReady(false)
    try {
      const response = await accountsApi.catalog()
      if (current()) {
        setCat(response.channels)
        setCatalogError(null)
      }
    } catch (error) {
      if (current()) setCatalogError(publicErrorMessage(error, '无法读取可用来源，请重试。'))
    } finally {
      if (current()) setCatalogReady(true)
    }
  }, [])

  const refresh = useCallback(() => Promise.all([reload(), readCatalog()]), [reload, readCatalog])
  useReadRefresh(refresh)
  useEffect(() => { void refresh() }, [refresh])

  const accountNames = useMemo(() => buildAccountNames(tree?.tree ?? []), [tree])
  return {
    cat, st, tree, bal, setupError, catalogError, balanceError, balanceBusy,
    anchorReady: layoutReady && catalogReady, accountNames,
    reload, readCatalog, inspectBalances, readBalances,
  }
}
