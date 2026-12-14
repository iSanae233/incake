import { useI18n } from "../../i18n"
import { useEffect, useRef, useState } from 'react'

import { accountsApi } from '../../api/accounts'
import { publicErrorMessage } from '../../api/errors'

import type { CatalogChannel, SelectedAsset, SetupState } from '../../api/types'

import { AccountSelect } from '../AccountSelect'
import { Section, SectionBody, SectionHead } from '../layout/Section'
import { SecretInput } from '../SecretInput'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'

import { Input } from '../ui/input'

import { enterSubmits, formErrorAttrs, useScrollToFirstError } from '../../lib/form'
import { focusNavigationAnchor } from '../../lib/scroll'
import { SetupAlert } from './SetupFeedback'
import { toastUnexpectedFailure } from '../../lib/toast'

import {payloadOf,instanceNeeds,validFunding,fieldLabel} from './instanceModel'
const ALL_ROWS = '*'

 
function hashChannel(): string | null {
  const h = window.location.hash
  if (h === '#setup-fields') return 'setup-fields'
  try { return h.startsWith('#field-') ? decodeURIComponent(h.slice('#field-'.length)) : null }
  catch { return null }
}

export function InstanceFields({ cat, st, accountNames, onSaved, anchorReady = true }: {
  cat: CatalogChannel[]; st: Pick<SetupState, 'accounts' | 'assets' | 'funding_accounts' | 'wallet_funding'>
  accountNames: Record<string, string>
  onSaved: () => void
  anchorReady?: boolean
}) {
  const { t: uiText } = useI18n()
  const [edit, setEdit] = useState<Record<string, Record<string, string>>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [{ target }, setDestination] = useState(() => ({ target: hashChannel() }))
  const requested = useRef(true)
  const saving = useRef(false)
  const [error, setError] = useState<{ row: string; detail: string } | null>(null)
  const errorBody = useScrollToFirstError(error)
  const targetRow = useRef<HTMLDivElement>(null)
  const targetForm = useRef<HTMLFormElement>(null)

  const keyOf = (a: SelectedAsset) =>
    a.account_id || [a.channel, a.slot ?? '', a.tail ?? ''].join('|')

  const rows = st.assets
    .map((a) => { const c = cat.find(x => x.id === a.channel); return { a, c: c ? { ...c, needs: instanceNeeds(c).filter(f => !st.wallet_funding || f.key !== 'funding_account_id') } : undefined } })
    .filter((r) => (r.c?.needs ?? []).length > 0)

  const setField = (k: string, field: string, v: string) => {
    setError(current => current?.row === k || current?.row === ALL_ROWS ? null : current)
    setEdit((d) => ({ ...d, [k]: { ...(d[k] ?? {}), [field]: v, ...(field === 'funding_account_id' ? { funding_sub_account: '' } : {}) } }))
  }

  useEffect(() => {
    const requestAnchor = () => {
      requested.current = true
      setDestination({ target: hashChannel() })
    }
    window.addEventListener('hashchange', requestAnchor)
    window.addEventListener('popstate', requestAnchor)
    return () => {
      window.removeEventListener('hashchange', requestAnchor)
      window.removeEventListener('popstate', requestAnchor)
    }
  }, [])

  const targets = target ? rows.filter(row => row.a.account_id === target || row.a.channel === target) : []
  const first = targets.length === 1 ? targets[0] : undefined
  useEffect(() => {
    if (!requested.current || !target || !anchorReady) return
    const secret = first?.c?.needs.find(need => need.secret)
    if (first && secret && !(secret.key in (edit[keyOf(first.a)] ?? {}))) {
      setField(keyOf(first.a), secret.key, '')
      return
    }
    requested.current = false
    focusNavigationAnchor(first ? targetRow.current : targetForm.current)
  })

  if (!rows.length) return null
  const fundingReady = (a: SelectedAsset) => {
    const patch = edit[keyOf(a)]
    if (!patch || !('funding_account_id' in patch || 'funding_sub_account' in patch)) return true
    return validFunding(st.funding_accounts, patch.funding_account_id ?? a.funding_account_id ?? '', patch.funding_sub_account ?? a.funding_sub_account ?? '')
  }
  const invalidFunding = st.assets.some(asset => !fundingReady(asset))

   
  const save = (only?: string) => {
    if (saving.current) return
    saving.current = true
    const mark = only ?? ALL_ROWS
    setError(null)
    setBusy(mark)
    setSaved(null)
    const assets = st.assets.map((a) => {
      const k = keyOf(a)
      const patch = only === undefined || only === k ? edit[k] ?? {} : {}
      return { ...payloadOf(a), ...patch }
    })
    accountsApi.putSetup(assets, { createAccounts: false })
      .then(() => {
        setSaved(mark)
        setEdit((d) => {
          if (only === undefined) return {}
          const next = { ...d }
          delete next[only]
          return next
        })
        setDestination({ target: null })
        onSaved()
      })
      .catch(error => { setError({ row: mark, detail: publicErrorMessage(error, '没保存上，请重试。') }); toastUnexpectedFailure(error, '没保存上') })
      .finally(() => { saving.current = false; setBusy(null) })
  }

  

  const rowReady = (k: string, a: SelectedAsset, c: CatalogChannel) =>
    Object.entries(edit[k] ?? {}).some(([f, v]) =>
      v.trim() !== ''
      || ((c.needs ?? []).find((n) => n.key === f)?.optional === true
          && String(a[f] ?? '').trim() !== ''))

  const allReady = rows.some(({a, c}) => rowReady(keyOf(a), a, c!))
  return (
    <Section id="setup-fields">
      <SectionHead title={uiText("账单账户信息", "Statement account details")} />
      <SectionBody>
      <div ref={errorBody}>
      <form ref={targetForm} tabIndex={-1} {...enterSubmits(() => save(), busy !== null || !allReady || invalidFunding)}
            className="flex flex-col gap-4 outline-none focus-visible:ring-3 focus-visible:ring-bright">
        {rows.map(({ a, c }) => {
          const k = keyOf(a)
          const anchor = first?.a === a
          const open = k in edit
          const fieldNotes = (c!.needs ?? []).filter(field => field.hint)
          return (
            <div key={k} data-field-row data-channel={a.channel}
                 ref={anchor ? targetRow : undefined}
                 tabIndex={anchor ? -1 : undefined}
                 id={anchor ? `field-${target}` : undefined}
                 className="flex min-w-0 flex-col gap-3 rounded-input outline-none focus-visible:ring-3 focus-visible:ring-bright">
              <h3 className="m-0 text-sm font-bold [overflow-wrap:anywhere]">{a.display_name || a.label}</h3>
              <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
              {(c!.needs ?? []).map((n) => {
                 
                 
                 
                const configured = Boolean(a.secrets?.[n.key])
                const touched = n.key in (edit[k] ?? {})
                const locked = n.secret === true && configured && !touched
                const cur = edit[k]?.[n.key]
                  ?? (n.secret ? '' : String(a[n.key] ?? ''))
                return (
                  <label key={`${k}-${n.key}`} className="flex flex-col gap-1.5">
                    <span className="text-min text-ink-3">
                      {n.key === 'tail' ? uiText(fieldLabel(n), 'Last four card digits')
                          : n.key === 'pdf_password' ? uiText(fieldLabel(n), 'PDF opening password') : fieldLabel(n)}
                    </span>
                    {locked ? (
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="text-sm text-ink-2">
                          {uiText("已保存账单密码", "Statement password saved")}
                        </span>
                        <Button size="sm" variant="secondary"
                                onClick={() => setField(k, n.key, '')}>
                          {uiText("添加另一个密码", "Add another password")}
                        </Button>
                      </span>
                    ) : (
                      <>
                        {
}
                        {n.key === 'funding_account_id' ? <AccountSelect fundingAccounts={st.funding_accounts ?? []}
                          value={cur} clearable placeholder={uiText("稍后设置", "Set up later")} disabled={busy !== null}
                          selectedName={st.accounts.find(account => account.id === cur)?.name}
                          subAccount={edit[k]?.funding_sub_account ?? a.funding_sub_account ?? ''}
                          subAccountName={accountNames[edit[k]?.funding_sub_account ?? a.funding_sub_account ?? '']}
                          onSubAccountChange={account => setField(k, 'funding_sub_account', account)}
                          onChange={id => setField(k, n.key, id)}/> : n.secret ? (
                          <SecretInput disabled={busy !== null} value={cur} placeholder={n.placeholder ?? ''}
                                       onChange={(v) => setField(k, n.key, v)} />
                        ) : (
                          <Input autoComplete="off" disabled={busy !== null}
                                 placeholder={n.placeholder ?? ''}
                                 value={cur}
                                 onChange={(e) => setField(k, n.key, e.target.value)} />
                        )}
                      </>
                    )}
                  </label>
                )
              })}
              </div>
              {fieldNotes.length > 0 && <details>
                <summary className="w-fit cursor-pointer rounded-input text-sm text-ink-2 focus-visible:ring-3 focus-visible:ring-bright">{uiText("填写说明", "Instructions")}</summary>
                <dl className="mt-2 mb-0 grid gap-x-4 gap-y-1 whitespace-pre-wrap text-min text-ink-3 sm:grid-cols-[auto_1fr]">
                  {fieldNotes.map(field => <div key={field.key} className="contents">
                    <dt className="font-bold">{fieldLabel(field)}</dt><dd className="m-0">{field.hint}</dd>
                  </div>)}
                </dl>
              </details>}
              {error?.row === k && <div {...formErrorAttrs}><SetupAlert tone="bad">{error.detail}</SetupAlert></div>}
              {open && (
                <div className="flex flex-wrap items-center gap-2">
                  <Button type="button" size="sm" variant="outline" disabled={!rowReady(k, a, c!) || busy !== null || !fundingReady(a)}
                          loading={busy === k} onClick={() => save(k)}>
                    {uiText("保存", "Save")}
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy !== null}
                          onClick={() => setEdit((d) => {
                            const next = { ...d }
                            delete next[k]
                            return next
                          })}>
                    {uiText("取消", "Cancel")}
                  </Button>
                </div>
              )}
              {saved === k && !open && <span><Badge variant="ok">{uiText("已保存", "Saved")}</Badge></span>}
            </div>
          )
        })}
        {error?.row === ALL_ROWS && <div {...formErrorAttrs}><SetupAlert tone="bad">{error.detail}</SetupAlert></div>}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={!allReady || busy !== null || invalidFunding}
                  loading={busy === ALL_ROWS}>
            {uiText("保存全部", "Save all")}
          </Button>
          {saved === ALL_ROWS && <Badge variant="ok">{uiText("已保存", "Saved")}</Badge>}
        </div>
      </form>
      </div>
      </SectionBody>
    </Section>
  )
}

 
