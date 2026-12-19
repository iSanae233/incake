import { useI18n } from "../../i18n"
import { useEffect, useRef, useState } from 'react'

import { accountsApi } from '../../api/accounts'
import { ApiError } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { correctionTimestamp } from '../../lib/correctionPresentation'
import { Field } from '../Field'

import { Banner } from '../layout/Banner'

import type { CredStatus, CredentialVerification, SetupState } from '../../api/types'

import { Section, SectionBody, SectionHead } from '../layout/Section'
import { DisclosureRow } from '../Collapse'
import { ChannelLogo } from '../ChannelIcon'
import { SecretInput } from '../SecretInput'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'

import { Input } from '../ui/input'

import { enterSubmits, formErrorAttrs, useScrollToFirstError } from '../../lib/form'
import { focusNavigationAnchor } from '../../lib/scroll'

export function Credentials({ st, onSaved, anchorReady }: {
  st: Pick<SetupState, 'assets' | 'credentials'>
  onSaved: () => unknown
  anchorReady: boolean
}) {
  const { t: uiText } = useI18n()
  const [active, setActive] = useState<string | null>(null)
  const credentials = st.credentials.filter(credential => st.assets.some(asset => asset.channel === credential.channel))
  if (!credentials.length) return null
  return <Section>
    <SectionHead title={uiText("连接", "Connect")} />
    <SectionBody className="space-y-2">{credentials.map(credential => <CredBlock
      key={`${readContext()}:${credential.channel}`}
      cred={credential}
      scope={st.assets.filter(a => a.channel === credential.channel).map(a => a.display_name || a.label).filter(Boolean)}
      onSaved={onSaved}
      anchorReady={anchorReady}
      expanded={active === credential.channel}
      onExpandedChange={open => setActive(current => open ? credential.channel : current === credential.channel ? null : current)}
    />)}</SectionBody>
  </Section>
}

export function CredBlock({
  cred,
  onSaved,
  anchorReady = true,
  expanded = true,
  onExpandedChange,
  scope = [],
}: {
  scope?: string[]
  cred: CredStatus
  onSaved: () => unknown

  anchorReady?: boolean
  expanded?: boolean
  onExpandedChange?: (open: boolean) => void
}) {
  const { t: uiText } = useI18n()
  const connectionAnchor = `credentials-${cred.channel}`
  const connectionRegion = useRef<HTMLDivElement>(null)
  const readyNow = useRef(anchorReady)
  readyNow.current = anchorReady && expanded
  const expand = useRef(onExpandedChange)
  expand.current = onExpandedChange
  const anchorRequested = useRef(false)
  const focusPendingAnchor = () => {
    const region = connectionRegion.current
    if (!anchorRequested.current || !readyNow.current || !region) return
    if (location.hash !== `#${connectionAnchor}`) {
      anchorRequested.current = false
      return
    }
    anchorRequested.current = false
    focusNavigationAnchor(region)
  }
  useEffect(() => {
    const requestAnchor = () => {
      anchorRequested.current = location.hash === `#${connectionAnchor}`
      if (anchorRequested.current) expand.current?.(true)
      focusPendingAnchor()
    }
    requestAnchor()
    window.addEventListener('hashchange', requestAnchor)
    window.addEventListener('popstate', requestAnchor)
    return () => {
      window.removeEventListener('hashchange', requestAnchor)
      window.removeEventListener('popstate', requestAnchor)
    }
  }, [connectionAnchor])
  useEffect(() => {
    focusPendingAnchor()
  }, [anchorReady, expanded, connectionAnchor])
  const [vals, setVals] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<'save' | 'verify' | 'clear' | null>(null)
  const [open, setOpen] = useState(!cred.configured)
  const [receipt, setReceipt] = useState<CredStatus | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const pending = useRef(false),
    alive = useRef(true),
    sequence = useRef(0)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      sequence.current++
    }
  }, [])
  useEffect(() => {
    setReceipt(null)
    if (!cred.configured) setOpen(true)
  }, [cred])
  const errorBody = useScrollToFirstError(failure)
  const stored = receipt ?? cred
  const verification = stored.verification ?? {
    state: 'unverified',
    checked_at: null,
    code: null,
    message: null
  }
  const state = stored.configured ? verification.state : 'unverified'
  const message = verification.message || (state === 'limited' && stored.limited_hint
    ? uiText(stored.limited_hint, stored.limited_hint_en || stored.limited_hint) : null)
  const statusLabel = !stored.configured
    ? uiText('待填写', 'Not configured')
    : state === 'verified'
      ? uiText('验证通过', 'Verified')
      : state === 'limited'
        ? uiText('部分可用', 'Limited access')
        : state === 'failed'
          ? uiText('验证失败', 'Verification failed')
          : uiText('待验证', 'Not verified')
  const caption = stored.configured && open
    ? uiText(`原配置${statusLabel}`, `Saved settings (${statusLabel})`) : statusLabel
  const tone =
    state === 'verified' ? 'ok' : state === 'limited' ? 'warn' : state === 'failed' ? 'bad' : 'mut'
  const reset = () => {
    setVals({})
    setFieldErrors({})
    setFailure(null)
  }
  const edit = (key: string, value: string) => {
    if (pending.current) return
    setVals((old) => ({ ...old, [key]: value }))
    setFailure(null)
    setFieldErrors((old) => {
      const next = { ...old }
      delete next[key]
      return next
    })
  }
  const run = async (kind: 'save' | 'verify' | 'clear') => {
    if (pending.current) return
    if (kind === 'save') {
      const errors = Object.fromEntries(
        stored.fields
          .filter((f) => !f.optional && !vals[f.key]?.trim())
          .map((f) => [f.key, uiText(`请填写${f.label}`, `Enter ${f.label}`)])
      )
      if (Object.keys(errors).length) {
        setFieldErrors(errors)
        setFailure(uiText('请补齐必填项。', 'Complete the required fields.'))
        return
      }
    }
    if (kind === 'verify' && !stored.configured) return
    pending.current = true
    const ticket = ++sequence.current,
      context = readContext()
    const current = () => alive.current && sequence.current === ticket && readContext() === context
    const refresh = () => {
      void Promise.resolve()
        .then(onSaved)
        .catch(() => {
          if (current()) setFailure((old) => old ?? uiText('刷新失败，请重新打开账户页。', 'Refresh failed. Reopen Accounts.'))
        })
    }
    setBusy(kind)
    setFailure(null)
    setFieldErrors({})
    try {
      const result =
        kind === 'save'
          ? await accountsApi.putCredentials(
              cred.channel,
              Object.fromEntries(
                stored.fields
                  .filter((f) => Object.hasOwn(vals, f.key))
                  .map((f) => [f.key, vals[f.key]!])
              )
            )
          : kind === 'verify'
            ? await accountsApi.verifyCredentials(cred.channel)
            : await accountsApi.clearCredentials(cred.channel)
      if (!current()) return
      if (
        kind === 'save' &&
        (!result.configured || !['verified', 'limited'].includes(result.verification?.state))
      ) {
        setFailure(uiText('请刷新核对验证和保存结果。', 'Refresh to verify the saved settings.'))
        refresh()
        return
      }
      setReceipt(result)
      if (kind === 'save' || kind === 'clear') {
        reset()
        setOpen(kind === 'clear')
      }
      refresh()
    } catch (error) {
      if (!current()) return
      const apiError = error instanceof ApiError ? error : null
      const body = apiError?.body as {
        verification?: CredentialVerification
        field?: string
      } | null
      const message = body?.verification?.message || apiError?.detail || uiText('请求未完成，请稍后重试。', 'Request incomplete. Try again.')
      const key = body?.field?.split('.').at(-1)
      if (key && stored.fields.some((f) => f.key === key)) setFieldErrors({ [key]: message })
      setFailure(
        kind === 'save' && apiError?.status === 422
          ? uiText(`验证失败，未保存。${message}`, `Verification failed. Changes not saved. ${message}`)
          : kind === 'save' && (!apiError || apiError.status === 0 || apiError.status >= 500)
            ? uiText('正在核实验证和保存结果…', 'Checking verification and save status…')
            : message
      )
      if (
        apiError?.status === 409 ||
        kind === 'verify' ||
        (kind === 'save' && (!apiError || apiError.status === 0 || apiError.status >= 500))
      ) {
        setReceipt(null)
        refresh()
      }
    } finally {
      if (current()) {
        pending.current = false
        setBusy(null)
      }
    }
  }
  const body = (
        <SectionBody>
          <div
            ref={errorBody}
            className="flex flex-col gap-3"
            data-credential-channel={cred.channel}
            aria-busy={Boolean(busy)}
          >
            <div className="flex flex-wrap items-center gap-2" aria-live="polite">
              {!onExpandedChange && <Badge variant={tone}>{caption}</Badge>}
              {stored.configured && state !== 'unverified' && verification.checked_at && (
                <span className="text-min text-ink-3">
                  {uiText("上次验证：", "Last verified: ")}
                  <time dateTime={verification.checked_at}>
                    {correctionTimestamp(verification.checked_at)}
                  </time>
                </span>
              )}
            </div>
            {stored.configured &&
              (state === 'failed' || state === 'limited') && !open &&
              message && (
                <p
                  className={`m-0 text-sm ${state === 'failed' ? 'text-neg' : state === 'limited' ? 'text-warn' : 'text-ink-2'}`}
                >
                  {message}
                </p>
              )}
            {failure && (
              <div {...formErrorAttrs}>
                <Banner tone="bad">{failure}</Banner>
              </div>
            )}
            {busy && (
              <p className="m-0 text-sm text-ink-2" role="status">
                {busy === 'clear'
                  ? uiText("正在清除本机凭据…", "Clearing local credentials…")
                  : busy === 'save'
                    ? uiText("正在验证，验证通过后保存…", "Verifying before saving…")
                    : uiText("正在验证已保存的配置…", "Verifying saved settings…")}
              </p>
            )}
            {stored.howto && open && (
              <DisclosureRow compact title={uiText("获取连接信息", "Get connection details")}>
                <ol className="mb-0 mt-2 list-decimal space-y-1 pl-5">
                {stored.howto.steps.map((s) => (
                  <li key={s} className="text-min leading-notes text-ink-2">
                    {s}
                  </li>
                ))}
                {stored.howto.warn && (
                  <li className="text-min leading-notes text-warn">{stored.howto.warn}</li>
                )}
                </ol>
              </DisclosureRow>
            )}
            {open ? (
              <form
                {...enterSubmits(() => {
                  void run('save')
                }, Boolean(busy))}
              >
                <fieldset disabled={Boolean(busy)} className="m-0 min-w-0 space-y-3 border-0 p-0">
                  <div className="grid gap-2.5 [grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr))]">
                    {stored.fields.map((f) => (
                      <Field
                        key={f.key}
                        label={(f.key === 'tail' ? uiText(f.label, 'Last four card digits')
                          : f.key === 'pdf_password' ? uiText(f.label, 'PDF opening password') : f.label)
                          + (f.optional ? uiText('（选填）', ' (optional)') : '')}
                        error={fieldErrors[f.key]}
                      >
                        {f.secret ? (
                          <SecretInput
                            value={vals[f.key] ?? ''}
                            placeholder={f.placeholder}
                            disabled={Boolean(busy) || !expanded}
                            onChange={(value) => edit(f.key, value)}
                          />
                        ) : (
                          <Input
                            autoComplete="off"
                            value={vals[f.key] ?? ''}
                            placeholder={f.placeholder}
                            disabled={Boolean(busy)}
                            onChange={(event) => edit(f.key, event.target.value)}
                          />
                        )}
                      </Field>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button type="submit" loading={busy === 'save'} disabled={Boolean(busy)}>
                      {uiText("验证并保存", "Verify and save")}
                    </Button>
                    {stored.configured && (
                      <Button
                        variant="outline"
                        disabled={Boolean(busy)}
                        onClick={() => {
                          if (!pending.current) {
                            reset()
                            setOpen(false)
                          }
                        }}
                      >
                        {uiText("取消", "Cancel")}
                      </Button>
                    )}
                  </div>
                </fieldset>
              </form>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                {stored.configured && (
                  <Button
                    loading={busy === 'verify'}
                    disabled={Boolean(busy)}
                    onClick={() => {
                      void run('verify')
                    }}
                  >
                    {uiText("验证现有配置", "Verify saved settings")}
                  </Button>
                )}
                <Button
                  variant="secondary"
                  disabled={Boolean(busy)}
                  onClick={() => {
                    reset()
                    setOpen(true)
                  }}
                >
                  {uiText("重新填写", "Enter again")}
                </Button>
                <Button
                  variant="danger"
                  loading={busy === 'clear'}
                  disabled={Boolean(busy)}
                  onClick={() => {
                    void run('clear')
                  }}
                >
                  {uiText("清除凭据", "Clear credentials")}
                </Button>
              </div>
            )}
          </div>
        </SectionBody>
  )
  return (
    <div
      id={connectionAnchor}
      ref={connectionRegion}
      tabIndex={-1}
      role="region"
      aria-label={uiText(`连接 ${stored.name}`, `Connect ${stored.name}`)}
      data-credential-anchor={cred.channel}
      className="outline-none focus-visible:ring-3 focus-visible:ring-bright"
    >
      {onExpandedChange ? <DisclosureRow title={stored.name} keepMounted open={expanded} onOpenChange={onExpandedChange}
        icon={<ChannelLogo id={cred.channel} label={stored.name} size={38}/>}
        meta={<span className={state === 'failed' ? 'text-neg' : state === 'limited' ? 'text-warn' : undefined}>
          {caption}{Object.values(vals).some(Boolean) && uiText('　未保存', '　Unsaved changes')}
        </span>} id={connectionAnchor + '-body'}>
        <div className="px-2 pb-4 sm:pl-14">
          {scope.length > 1 && <p className="m-0 text-sm text-ink-2 [overflow-wrap:anywhere]">
            {uiText('共用此连接的账户', 'Accounts using this connection')} {scope.join(uiText('、', ', '))}
          </p>}
          {body}
        </div>
      </DisclosureRow> : <Section>
        <SectionHead title={uiText(`连接 ${stored.name}`, `Connect ${stored.name}`)} />
        {body}
      </Section>}
    </div>
  )
}
