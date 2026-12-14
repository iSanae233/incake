import { CakeWait } from '../CakeWait'
import { useI18n } from "../../i18n"
import { useEffect } from 'react'
import { accountsApi } from '../../api/accounts'
import { corrections, sourceReviewPath, voucherPath, correctionOptionsPath } from '../../api/corrections'
import { useRead } from '../../api/useRead'
import type { CorrectionOperation } from '../../api/correctionTypes'
import { isDraftManualRef } from '../../api/correctionTypes'
import type { EntryOption } from '../../api/types'
import { ManualEntryFields } from '../ManualEntryFields'
import { DoubleEntryFields, useDoubleEntryOptions } from '../DoubleEntryFields'
import type { DoubleEntryInput, DoubleEntryTarget } from '../../api/doubleEntry'
import { AdjustmentEditor } from './AdjustmentEditor'
import { EntryPatchEditor } from './EntryPatchEditor'
import { VoucherPostings } from './VoucherPostings'
import { VoucherAdjustmentButton } from './VoucherEntry'
import { Banner } from '../layout/Banner'
import { Button } from '../ui/button'
import { manualEntryPatch, patchInitial, sameJson } from '../../lib/correctionUi'
import { BASE, navigate } from '../../router'
import { ChoiceGroup } from '../ChoiceGroup'
import { ManualTransactionFields } from '../ManualTransactionFields'
import { SourceSummaryText } from './SourceSummaryText'
import { VoucherDecisionEditor } from '../transactions/VoucherDecisionEditor'
import { decisionErrorField } from '../transactions/reviewDraft'
import { SourceFactEditor, SourceValueComparison } from './SourceFactEditor'
import { CandidateDifferences } from './SourceReviewPanel'
import { Checkbox } from '../ui/checkbox'

export function OperationEditor({ value, onChange, disabled, error, correctionId, draftRevision, draftBusinessDirty, draftSourceDirty, projectBusiness, businessReviewTarget, businessReviewExists, onBusinessReview, canRead, showOriginal = true, savedOperation = false, onReadyChange }: { value: CorrectionOperation; onChange: (next: CorrectionOperation) => void; disabled?: boolean; error?: { field?: string; detail: string; options?: EntryOption[] }; correctionId?: string; draftRevision?: string; draftBusinessDirty?: boolean; draftSourceDirty?: boolean; projectBusiness?: boolean; businessReviewTarget?: { month: string; group_id: string }; businessReviewExists?: boolean; onBusinessReview?: (operation: Extract<CorrectionOperation, { type: 'queue_decisions' }>) => void; canRead?: () => boolean; showOriginal?: boolean; savedOperation?: boolean; onReadyChange?: (ready: boolean) => void }) {
  const { t: uiText } = useI18n()
  const target = 'target' in value ? value.target : value.related_original
  const voucher = useRead(target ? voucherPath(target.locator) : null, () => corrections.voucher(target!.locator), canRead)
   
   
  const projection = projectBusiness && correctionId && draftRevision && !draftSourceDirty ? { correction_id: correctionId, draft_revision: draftRevision } : undefined
  const businessPath = projection && target ? voucherPath(target.locator, projection) : null
  const projected = useRead(businessPath, () => corrections.voucher(target!.locator, projection!), canRead)
  const businessVoucher = projectBusiness ? projected.data : voucher.data
  const businessRead = projectBusiness ? projected : voucher
  const business = businessVoucher?.business_edit
  const businessMatches = value.type === 'queue_decisions' && business?.available && business.group && business.queue_revision && value.month === business.month && Object.hasOwn(value.decisions, business.entry_id) && value.queue_revision === business.queue_revision
  useEffect(() => { if (value.type === 'queue_decisions' && target && (projectBusiness && !projection || businessRead.busy || businessRead.error || !businessMatches)) onReadyChange?.(false) }, [value.type, target?.locator, projectBusiness, businessPath, businessRead.busy, businessRead.error, businessMatches])
  const date = 'entry' in value ? value.entry.date : 'voucher' in value ? value.voucher.date : 'patch' in value ? value.patch.date || voucher.data?.transaction.date : voucher.data?.transaction.date
  const options = useRead(date ? correctionOptionsPath(date) : null, () => corrections.options(date), canRead)
  const sourceMonths = value.type === 'source_link' ? [...new Set([value.manual.month, ...(value.imported ? [value.imported.month] : [])])] : []
  const sourceOptions = useRead(sourceMonths.length ? correctionOptionsPath(undefined, sourceMonths) : null, () => corrections.options(undefined, sourceMonths), canRead)
  const draftLink = value.type === 'source_link' && isDraftManualRef(value.manual)
  const projectedLink = value.type === 'source_link' && Boolean(value.review_context || draftLink)
  const scopedLink = value.type === 'source_link' && Boolean(value.scope_revision || value.review_context || draftLink)
  const sourceQuery = value.type === 'source_link' ? { manual_locator: value.manual.locator, months: sourceMonths, include_nonexact: true, ...(projectedLink && correctionId && draftRevision ? { correction_id: correctionId, draft_revision: draftRevision } : {}) } : {}
  const canProject = !projectedLink || Boolean(correctionId && draftRevision && !draftBusinessDirty && (!draftLink || value.type === 'source_link' && isDraftManualRef(value.manual) && value.manual.correction_id === correctionId && value.review_context))
  const sourceReview = useRead(scopedLink && value.type === 'source_link' && canProject ? sourceReviewPath(value.manual.month, sourceQuery) : null, () => corrections.sourceReview(value.type === 'source_link' ? value.manual.month : '', sourceQuery), canRead)
  const doubleCreate = value.type === 'manual_create' && value.entry.kind === 'double_entry' ? value.entry : undefined
  const doubleUpdate = value.type === 'manual_update' && value.patch.kind === 'double_entry' ? value.patch : undefined
  const categories = useRead(value.type === 'manual_create' && !doubleCreate ? '/api/accounts' : null, accountsApi.accounts, canRead)
  if (value.type === 'manual_create' && doubleCreate) return <CorrectionDoubleEntry value={doubleCreate} disabled={disabled}
    savedOperation={savedOperation} canRead={canRead} onReadyChange={onReadyChange} error={error}
    onChange={entry => onChange({ ...value, entry, summary: undefined, display_changes: undefined })}/>
  if (value.type === 'manual_update' && doubleUpdate) return <CorrectionDoubleEntry value={doubleUpdate} disabled={disabled}
    savedOperation={savedOperation} canRead={canRead} onReadyChange={onReadyChange} error={error}
    target={value.target.entry_id ? { entry_id: value.target.entry_id, version: value.version } : undefined} targetLocator={value.target.locator}
    onChange={patch => onChange({ ...value, patch, summary: undefined, display_changes: undefined })}/>
  if (value.type === 'manual_create' && value.entry.kind !== 'double_entry') return <div>{categories.error && <Banner tone="bad">{categories.error}</Banner>}<ManualEntryFields value={value.entry} picks={categories.data} disabled={disabled} onReadyChange={onReadyChange}
    accountNames={Object.fromEntries((options.data?.accounts ?? []).map(account => [account.account, account.name]))}
    onCreated={categories.retry} onChange={entry => onChange({ ...value, entry, summary: undefined, display_changes: undefined })} failure={error}/></div>
  if (value.type === 'source_link') {
    const accountNames = Object.fromEntries((options.data?.accounts ?? []).map(account => [account.account, account.name]))
    if (scopedLink) {
      if (!canProject) return <Banner tone="warn">{uiText("请先保存修改，再核对手工记录。", "Save your changes before reviewing manual entries.")}</Banner>
      const item = sourceReview.data?.items.find(item => item.manual.locator === value.manual.locator)
      const candidate = value.decision !== 'not_in_statement' ? item?.candidates.find(candidate => candidate.candidate_id === value.candidate_id && candidate.revision === value.revision && candidate.scope_revision === value.scope_revision) : null
      const projectedContext = sourceReview.data?.review_context
      const contextValid = !projectedLink || Boolean(projectedContext && projectedContext.token === value.review_context && projectedContext.correction_id === correctionId)
      const valid = contextValid && (value.decision === 'not_in_statement' ? item?.review_id === value.review_id && item.revision === value.revision && sourceReview.data?.scope.revision === value.scope_revision : Boolean(candidate))
      return <div className="space-y-3 text-sm">
        {sourceReview.error && <Banner tone="warn">{sourceReview.error}<Button variant="outline" size="sm" onClick={sourceReview.retry}>{uiText("重试读取账单", "Reload statement")}</Button></Banner>}
        {sourceReview.busy && <CakeWait compact label={uiText("正在核对账单…", "Checking statement…")} />}
        {sourceReview.data && !valid && <Banner tone="warn">{projectedLink ? uiText("修改内容已变化，请移出旧核对结果后重新核对。", "Remove the previous result and review the revised entry.") : uiText("账单已变化，请回到确认页重新核对。", "Statement changed. Review it again on the confirmation page.")}</Banner>}
        {item && <div className="grid gap-4 sm:grid-cols-2">
          <SourceSummaryText label={uiText("手工记录", "Manual entry")} value={candidate?.manual_summary ?? item.manual_summary} accountNames={accountNames}/>
          {candidate && <SourceSummaryText label={uiText("账单记录", "Statement transaction")} value={candidate.imported_summary} accountNames={accountNames}/>}
        </div>}
        {candidate && <><CandidateDifferences value={candidate}/>
          <div inert={disabled || !valid}><ChoiceGroup size="default" label={uiText("核对结果", "Review result")} value={value.decision} options={candidate.allowed_decisions.map(decision => ({ value: decision, label: decision === 'same_transaction' ? '同一笔，关联账单' : '两笔记录，分别保留' }))} onChange={decision => { if (decision === 'same_transaction' || decision === 'keep_both') onChange({ ...value, imported: candidate.imported, candidate_id: candidate.candidate_id, decision, use_source_decision: false }) }}/></div>
          {value.decision === 'same_transaction' && candidate.use_source_decision_allowed && <label className="flex items-center gap-2"><Checkbox checked={value.use_source_decision === true} disabled={disabled || !valid} onCheckedChange={checked => onChange({ ...value, use_source_decision: checked === true })}/>{uiText("采用账单的记账方式", "Use statement treatment")}</label>}
          {candidate.blocked_reason && <Banner tone="warn">{candidate.blocked_reason}</Banner>}
        </>}
        {value.decision === 'not_in_statement' && <p>{uiText("本次账单未包含这笔。", "This transaction is missing from the statement.")}</p>}
      </div>
    }
    if (value.decision === 'not_in_statement') return <p className="text-sm">{uiText("本次账单未包含这笔。", "This transaction is missing from the statement.")}</p>
    const candidate = sourceOptions.data?.manual_source_candidates.find(candidate => candidate.candidate_id === value.candidate_id && candidate.revision === value.revision)
    return <div className="space-y-2 text-sm"><p>{value.decision === 'same_transaction' ? uiText("同一笔，关联账单", "Same transaction, link to statement") : uiText("两笔不同交易，分别保留", "Separate transactions, keep both")}</p>
      {sourceOptions.error && <Banner tone="warn">{sourceOptions.error}<Button variant="outline" size="sm" onClick={sourceOptions.retry}>{uiText("重试读取账单", "Reload statement")}</Button></Banner>}
      {candidate && <div inert={disabled} className="space-y-3">
        <div className="grid gap-4 sm:grid-cols-2">
          <SourceSummaryText label={uiText("手工记录", "Manual entry")} value={candidate.manual_summary} accountNames={accountNames}/>
          <SourceSummaryText label={uiText("账单记录", "Statement transaction")} value={candidate.imported_summary} accountNames={accountNames}/>
        </div>
        <ChoiceGroup size="default" label={uiText("核对结果", "Review result")} value={value.decision} options={candidate.allowed_decisions.map(decision => ({ value: decision, label: decision === 'same_transaction' ? '同一笔，建立关联' : '两笔分别保留' }))} onChange={decision => {
        if (candidate.allowed_decisions.includes(decision as 'same_transaction' | 'keep_both')) onChange({ ...value, decision: decision as 'same_transaction' | 'keep_both', summary: undefined, display_changes: undefined })
      }}/></div>}
      {sourceOptions.data && !candidate && <Banner tone="warn">{uiText("账单已变化，请重新核对。", "Statement changed. Review it again.")}</Banner>}
    </div>
  }
  if (value.type === 'source_correct' && voucher.data?.source_edit) {
    const business = projected.data?.business_edit
    const categoryMismatch = business?.group?.decision_issue?.code === 'currency_mismatch' && business.group.decision_issue.field === 'account'
    const currentCategoryName = voucher.data.entry_view?.category_cn
    const requested = business && businessReviewTarget?.month === business.month && businessReviewTarget.group_id === business.entry_id
    return <div className="space-y-3">{correctionId && <VoucherPostings snapshot={voucher.data} compact/>}<SourceFactEditor source={voucher.data.source_edit} value={value} onChange={onChange} disabled={disabled} error={error} canRead={canRead} onReadyChange={onReadyChange}/>
      {projectBusiness && !businessReviewExists && <>
        {draftSourceDirty ? <p className="text-sm text-ink-2">{uiText("请先保存账单修改，再选择记账方式。", "Save the statement changes before choosing how to post.")}</p> : <>
          {projected.busy && <CakeWait compact label={uiText("正在核对记账方式…", "Checking how to post…")} />}
          {projected.error && <Banner tone="warn">{projected.error}<Button variant="outline" size="sm" onClick={projected.retry}>{uiText("重试", "Retry")}</Button></Banner>}
          {business?.available && business.group && business.queue_revision && (business.group.resolved === false || requested) && <Banner tone="warn"><div data-projected-business-required className="space-y-2">
            <p className="m-0">{categoryMismatch ? `原类别${currentCategoryName ? '「'+currentCategoryName+'」' : ''}不支持修改后的币种，请重新选择。` : uiText("修改后，原记账方式不再适用。", "The previous posting method no longer applies.")}</p>
            <Button variant="outline" size="sm" disabled={disabled || projected.busy || Boolean(projected.error) || !onBusinessReview} onClick={() => onBusinessReview?.({ type: 'queue_decisions', related_original: target!, month: business.month, queue_revision: business.queue_revision!, decisions: { [business.entry_id]: business.decision } })}>{categoryMismatch ? uiText("重新选择类别", "Choose another category") : uiText("重新选择记账方式", "Choose a posting method")}</Button>
          </div></Banner>}
          {requested && !business?.available && business?.reason && <Banner tone="warn">{business.reason}</Banner>}
        </>}
      </>}
    </div>
  }
  if (value.type === 'source_correct') return <p role="status" className="text-sm text-ink-3">{voucher.error || uiText("正在读取这笔账单…", "Loading transaction…")}</p>
  if (value.type === 'queue_decisions' && projectBusiness && !projection) return <Banner tone="warn">{uiText("请移出旧的确认内容，保存账单修改后重新选择。", "Remove the previous decision and save your changes before choosing again.")}</Banner>
  if (value.type === 'queue_decisions' && target && (businessRead.busy || businessRead.error)) return <div>{businessRead.error ? <Banner tone="warn">{businessRead.error}<Button variant="outline" size="sm" onClick={businessRead.retry}>{uiText("重试读取记账方式", "Reload posting methods")}</Button></Banner> : <p role="status">{uiText("正在读取记账方式…", "Loading posting methods…")}</p>}</div>
  if (value.type === 'queue_decisions' && projectBusiness && !businessVoucher?.business_edit?.available) return <Banner tone="warn">{businessVoucher?.business_edit?.reason || uiText("这笔记录暂时不能修改，请重新读取。", "Entry cannot be edited. Reload it first.")}<Button variant="outline" size="sm" onClick={businessRead.retry}>{uiText("重试", "Retry")}</Button></Banner>
  if (value.type === 'queue_decisions' && businessVoucher?.business_edit?.available) {
    const business = businessVoucher.business_edit
    if (value.month !== business.month || !Object.hasOwn(value.decisions, business.entry_id) || value.queue_revision !== business.queue_revision) return <Banner tone="warn">{uiText("这笔记录的确认内容已变化，请重新读取。", "Decision changed. Reload the entry.")}</Banner>
    return <div className="space-y-4">{correctionId && businessVoucher && <VoucherPostings snapshot={businessVoucher} compact/>}{projection && businessVoucher?.source_edit && business.group && <SourceValueComparison source={businessVoucher.source_edit} after={{ date: business.group.date, amount: business.group.actions.amount ?? undefined, currency: business.group.actions.currency ?? undefined, account_id: business.group.actions.source_account ?? undefined }}/>}<VoucherDecisionEditor key={(businessPath ?? '') + ':' + (draftRevision ?? '') + ':' + business.month + ':' + business.entry_id + ':' + business.queue_revision} business={business} reference={target!} value={value.decisions[business.entry_id] ?? null} disabled={disabled} error={error} canRead={canRead} onReadyChange={onReadyChange} projection={projection} allowSavedDecision={Boolean(correctionId)} currentCategoryName={businessVoucher?.entry_view?.category_cn ?? undefined}
      onChange={(decision, queue_revision) => onChange({ ...value, queue_revision, decisions: { [business.entry_id]: decision }, summary: undefined, display_changes: undefined })}/>
    </div>
  }
  if (value.type === 'voucher_update') return <div className="space-y-3">
    {draftBusinessDirty && <Banner tone="warn">{uiText("请先保存草稿，再调整这笔凭证。", "Save the draft before adjusting this entry.")}</Banner>}
    <VoucherAdjustmentButton reference={value.target} label={uiText("调整该笔凭证", "Edit journal entry")}
      disabled={disabled || !correctionId || !draftRevision || Boolean(draftBusinessDirty)}
      projection={correctionId && draftRevision ? { correction_id: correctionId, draft_revision: draftRevision } : undefined}/>
  </div>
  if (value.type === 'market_review') return <p className="m-0 text-sm">{value.month} {uiText("的月末行情将在候选中核对。", "month-end prices will be checked during preview.")}</p>
  if (value.type === 'queue_decisions' || value.type === 'queue_balances') return <div className="space-y-3 text-sm">
    <p>{value.summary || (value.type === 'queue_decisions' ? uiText("修改确认内容", "Edit decision") : uiText("修改期末余额", "Edit closing balance"))}</p>{value.display_changes?.map((change, index) => <p key={index}>{change.label}：{decisionText(change.before)} → {decisionText(change.after)}</p>)}
    <Button variant="outline" size="sm" disabled={!correctionId || !value.operation_id || disabled} onClick={() => {
      const entries = value.type === 'queue_decisions' ? Object.keys(value.decisions) : []
      navigate(BASE + '/month/' + encodeURIComponent(value.month) + '?' + new URLSearchParams({ step: '2', correction: correctionId!, operation: value.operation_id!, ...(entries.length === 1 ? { group: entries[0]! } : {}) }))
    }}>{value.type === 'queue_decisions' ? uiText("修改确认内容", "Edit decision") : uiText("修改期末余额", "Edit closing balance")}</Button>
  </div>
  return <div className="space-y-3">
    {voucher.error && <Banner tone="warn">{voucher.error}<Button variant="outline" size="sm" onClick={voucher.retry}>{uiText("重试读取凭证", "Reload entry")}</Button></Banner>}
    {options.error && <Banner tone="warn">{options.error}<Button variant="outline" size="sm" onClick={options.retry}>{uiText("重试读取科目", "Reload accounts")}</Button></Banner>}
    {showOriginal && voucher.data && <details><summary className="cursor-pointer text-sm text-ink-2">{uiText("查看原凭证", "View original entry")}</summary><div className="mt-3"><VoucherPostings snapshot={voucher.data}/></div></details>}
    {'voucher' in value ? options.data ? <AdjustmentEditor value={value.voucher} options={options.data} disabled={disabled} fieldError={error} onChange={next => onChange({ ...value, voucher: next, summary: undefined, display_changes: undefined })}/>
      : <p role="status" className="text-sm text-ink-3">{uiText("正在读取调整科目…", "Loading adjustment accounts…")}</p>
      : value.type === 'manual_update' && value.patch.kind !== 'double_entry' && voucher.data?.capabilities.editable_fields.includes('kind') && voucher.data.edit_values?.kind && voucher.data.edit_values.kind !== 'double_entry' ? <ManualTransactionFields
        value={{ ...voucher.data.edit_values, note: voucher.data.edit_values.note ?? '', kind: voucher.data.edit_values.kind, date: voucher.data.edit_values.date, amount: voucher.data.edit_values.amount ?? '', account_id: voucher.data.edit_values.account_id ?? '', ...value.patch }}
        fields={voucher.data.capabilities.editable_fields} original={voucher.data.edit_values} targetLocator={value.target.locator} disabled={disabled} failure={error} canRead={canRead} onReadyChange={onReadyChange}
        onChange={next => onChange({ ...value, patch: manualEntryPatch(next, voucher.data!.edit_values?.kind === 'double_entry' ? null : voucher.data!.edit_values, voucher.data!.capabilities.editable_fields), summary: undefined, display_changes: undefined })}/>
      : 'patch' in value && value.patch.kind !== 'double_entry' ? voucher.data ? <EntryPatchEditor fields={voucher.data.capabilities.editable_fields} initial={voucher.data.edit_values as unknown as Record<string, unknown> | undefined}
        month={value.target.month} targetId={value.target.entry_id}
        accountNames={Object.fromEntries((options.data?.accounts ?? []).map(account => [account.account, account.name]))}
        value={{ ...patchInitial(voucher.data.edit_values?.kind === 'double_entry' ? null : voucher.data.edit_values, voucher.data.capabilities.editable_fields), ...value.patch }} disabled={disabled} fieldError={error}
        onChange={next => {
          const initial = patchInitial(voucher.data!.edit_values?.kind === 'double_entry' ? null : voucher.data!.edit_values, voucher.data!.capabilities.editable_fields)
          const patch = Object.fromEntries(Object.entries(next).filter(([key, item]) => !sameJson(item, initial[key])))
          onChange({ ...value, patch, summary: undefined, display_changes: undefined })
        }}/>
        : <p role="status" className="text-sm text-ink-3">{uiText("正在读取当前凭证…", "Loading current entry…")}</p>
      : <p className="text-sm text-ink-2">{uiText("预览后确认修改。", "Preview changes before confirming.")}</p>}
  </div>
}
function CorrectionDoubleEntry({ value, disabled, error, onChange, target, targetLocator, savedOperation, canRead, onReadyChange }: {
  value: DoubleEntryInput
  disabled?: boolean
  error?: { detail: string }
  onChange: (value: DoubleEntryInput) => void
  target?: DoubleEntryTarget
  targetLocator?: string
  savedOperation: boolean
  canRead?: () => boolean
  onReadyChange?: (ready: boolean) => void
}) {
  const options = useDoubleEntryOptions(value, true, canRead, targetLocator)
  return <div className="space-y-3">
    {error && <Banner tone="bad">{error.detail}</Banner>}
    <DoubleEntryFields value={value} onChange={onChange} target={target} disabled={disabled} optionsRead={options}
      savedPreview={savedOperation} onReadyChange={onReadyChange}/>
  </div>
}
function decisionText(value: unknown) {
  return value == null ? '—' : typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' ? String(value)
    : Array.isArray(value) && value.every(item => typeof item === 'string') ? value.join('、') : '详见确认表单'
}
 
export function operationErrorIsInline(value: CorrectionOperation, field: string | undefined): boolean {
  if (!field) return false
  if (value.type === 'queue_decisions') return Object.keys(value.decisions).some(id => {
    const local = decisionErrorField(field, id)
    return Boolean(local && /^(?:account|transfer_account|add_rule|durable(?:_name|_life_months|_residual_rate|_method)?|repayment(?:\.(?:liability_account|interest_account|principal|interest))?|external_purpose(?:\.(?:account|note))?|refund(?:\.(?:original|account|note))?|borrowing(?:\.(?:liability_account|note))?)$/.test(local))
  })
  if ('voucher' in value) return /(?:^|\.)(?:date|narration|lines\.\d+\.(?:account|debit|credit))$/.test(field)
  if (value.type === 'manual_create' && value.entry.kind === 'double_entry' || value.type === 'manual_update' && value.patch.kind === 'double_entry') return true
  if ('entry' in value) return ['kind','date','amount','currency','account_id','sub_account','to_account_id','to_sub_account','category','payee','note'].includes(field.split('.').at(-1)!)
  if ('patch' in value) return ['kind','date','amount','currency','account_id','sub_account','to_account_id','to_sub_account','transfer_account_id','category','payee','note'].includes(field.split('.').at(-1)!)
  return false
}
