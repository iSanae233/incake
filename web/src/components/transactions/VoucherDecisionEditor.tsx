import { useI18n } from "../../i18n"
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { readContext } from '../../api/readCache'
import { accountsApi } from '../../api/accounts'
import { ApiError } from '../../api/errors'
import type { Decision, Vocab } from '../../api/types'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'
import { equalValue, newDraft, reconcileDraft } from './reviewDraft'
import type { ReviewDraft } from './reviewDraft'
import type { BusinessEdit } from '../../api/correctionTypes'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import { corrections, type VoucherProjectionQuery } from '../../api/corrections'



import { DecisionEditor } from './DecisionEditor'
export function VoucherDecisionEditor({
  business,
  reference,
  value,
  onChange,
  disabled,
  error,
  onReadyChange,
  canRead,
  projection,
  allowSavedDecision = false,
  currentCategoryName,
  formSubmit,
  formTail
}: {
  business: BusinessEdit
  value: Decision | null
  onChange: (decision: Decision, revision: string) => void
  reference: VoucherRef
  disabled?: boolean
  error?: { field?: string; detail: string }
  onReadyChange?: (ready: boolean) => void
  canRead?: () => boolean
  projection?: VoucherProjectionQuery
  allowSavedDecision?: boolean
  formSubmit?: { id: string; submit: () => void; blocked: boolean }
  formTail?: ReactNode
  currentCategoryName?: string
}) {
  const { t: uiText } = useI18n()
  const [group, setGroup] = useState(business.group)
  const revision = useRef(business.queue_revision ?? '')
  const [vocab, setVocab] = useState<Vocab | null>(null)
  const [businessReadError, setBusinessReadError] = useState<string | null>(null)
  const [, repaint] = useState(0)
  const context = readContext()
  const entry = useRef<ReviewDraft | null>(null)
  if (!entry.current && group)
    entry.current = newDraft({ ...group, decision: value ?? business.decision ?? group.decision })
  const reloadAccounts = async () => {
    const result = await accountsApi.accounts()
    if (readContext() !== context || (canRead && !canRead())) return null
    setVocab(result.vocab)
    return result
  }
  const reloadQueue = async () => {
    if (canRead && !canRead()) return null
    try {
       
       
      const result = await corrections.voucher(reference.locator, projection)
      if (readContext() !== context || (canRead && !canRead())) return null
      const fresh = result.business_edit
      if (
        !fresh?.available ||
        !fresh.group ||
        !fresh.queue_revision ||
        fresh.month !== business.month ||
        fresh.entry_id !== business.entry_id
      )
        throw new ApiError(409, fresh?.reason || '原业务已变化，请重新打开当前凭证。')
      setGroup(fresh.group)
      revision.current = fresh.queue_revision
      setBusinessReadError(null)
      if (entry.current) reconcileDraft(entry.current, fresh.group, false)
      return { groups: [fresh.group] }
    } catch (failure) {
      if (readContext() === context)
        setBusinessReadError(
          failure instanceof ApiError ? failure.detail : '原业务读取失败，请重试。'
        )
      return null
    }
  }
  useEffect(() => {
    let active = true
    void accountsApi
      .accounts()
      .then((result) => {
        if (active && readContext() === context && (!canRead || canRead())) setVocab(result.vocab)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [context])
  if (!business.available || !group || !entry.current)
    return <Banner tone="warn">{business.reason || uiText("原业务当前不可修改，请重新核对来源。", "Review the source before editing the original transaction.")}</Banner>
  const names = [
    ...group.actions.category_accounts,
    ...(group.actions.counter_accounts ?? []),
    ...group.actions.transfer_accounts,
    ...group.actions.repayment_accounts,
    ...group.actions.interest_accounts,
    ...group.actions.refund_accounts,
    ...group.actions.borrowing_accounts
  ]
  return (
    <div>
      {businessReadError && (
        <Banner tone="warn">
          {businessReadError}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void reloadQueue()
            }}
          >
            {uiText("重试读取原业务", "Reload original transaction")}
          </Button>
        </Banner>
      )}
      <DecisionEditor
        g={group}
        month={business.month}
        queueRev={revision.current}
        durableProjection={projection && { ...projection, locator: reference.locator }}
        entry={entry.current}
        correctionMode
        embeddedEditor
        currentCategoryName={currentCategoryName}
        formSubmit={formSubmit}
        formTail={formTail}
        allowUnchanged={
          allowSavedDecision && (group.resolved || !equalValue(value, business.decision))
        }
        onReadyChange={onReadyChange}
        onEdit={() => {
          repaint((count) => count + 1)
          if (entry.current) onChange(entry.current.draft, revision.current)
        }}
        vocab={vocab}
        reloadAccounts={reloadAccounts}
        onReloadQueue={reloadQueue}
        cnOf={(account) => names.find((row) => row.account === account)?.name ?? '类别名称未提供'}
        readError={businessReadError}
        pendingSave={Boolean(disabled)}
        saveErr={error?.detail ?? null}
        saveField={error?.field ?? null}
        saveTone="bad"
      />
    </div>
  )
}

