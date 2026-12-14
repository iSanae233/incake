import { useI18n } from "../../i18n"
import type { Decision, QueueGroup, RefundCandidatesResp } from '../../api/types'
import { sameOriginal } from './reviewDraft'
import { RefundOriginalPicker } from '../RefundOriginalPicker'
import { Banner } from '../layout/Banner'
import { Field } from '../Field'
import { Input } from '../ui/input'
import { Button } from '../ui/button'

 
export function RefundBranch({ value, savedDecision, savedOriginal, mode, data, readonly, disabled, loading, error, accepted, readbackMissing, refundAccountName, fieldErr, onRetry, onChange, onModeChange, onReloadQueue }: {
 value: Decision['refund']; savedDecision: Decision['refund']; savedOriginal: QueueGroup['saved_original']; mode: 'linked' | 'manual'; data: RefundCandidatesResp | null; readonly: boolean; disabled: boolean; loading: boolean; error: string | null; accepted: boolean; readbackMissing: boolean; refundAccountName: string | null; fieldErr: (field: string) => string | null; onRetry: () => void; onChange: (value: Decision['refund']) => void; onModeChange: (mode: 'linked' | 'manual') => void; onReloadQueue: () => Promise<unknown>
}) {
  const { t: uiText } = useI18n()
 const editDraft = (patch: Pick<Decision, 'refund'>) => onChange(patch.refund)

  return (<>
                    {!savedOriginal && savedDecision?.original && (
                      <p data-saved-original-pending className="text-tiny text-ink-3">
                        {uiText("关联状态待核对。", "Match needs review.")}
                      </p>
                    )}
                    {savedOriginal && (
                      <div data-saved-original-status>
                        <p className="text-tiny text-ink-3">
                          {savedOriginal.valid
                            ? uiText("已关联原支出；下次入账生效。", "Original expense linked. Applies on next posting.")
                            : readonly
                              ? uiText("原支出关联待核对。", "Review the original expense match.")
                              : uiText("原支出关联待核对。请重新选择原支出并确认关联。", "Select the original expense again and confirm the match.")}
                        </p>
                        {savedOriginal.issue && (
                          <Banner tone="warn">{savedOriginal.issue.detail}</Banner>
                        )}
                      </div>
                    )}
                    {!readonly && (
                      <>
                        {mode === 'linked' && (
                          <>
                            <RefundOriginalPicker
                              data={data}
                              loading={loading}
                              error={error}
                              value={value?.original ?? null}
                              disabled={disabled}
                              savedOriginal={
                                savedOriginal?.original ?? savedDecision?.original ?? null
                              }
                              savedSummary={savedOriginal?.summary ?? null}
                              savedInvalid={savedOriginal?.valid === false}
                              refundAccountName={refundAccountName}
                              accepted={accepted}
                              fieldError={fieldErr('refund.original') ?? fieldErr('refund')}
                              onRetry={onRetry}
                              onPick={(original) => {
                                if (
                                  disabled ||
                                  !data?.candidates.some(
                                    (c) =>
                                      c.selectable === true && sameOriginal(c.original, original)
                                  )
                                )
                                  return
                                editDraft({
                                  refund: {
                                    original: {
                                      month: original.month,
                                      entry_id: original.entry_id,
                                      basis_revision: original.basis_revision
                                    },
                                    note: value?.note ?? ''
                                  }
                                })
                              }}
                            />
                            <Field label={uiText("退款说明", "Refund details")} error={fieldErr('refund.note') ?? undefined}>
                              <Input
                                data-refund-note
                                value={value?.note ?? ''}
                                disabled={disabled}
                                onChange={(event) => {
                                  const original = value?.original
                                  editDraft({
                                    refund: original
                                      ? { original, note: event.target.value }
                                      : { account: '', note: event.target.value }
                                  })
                                }}
                              />
                            </Field>
                            <Button
                              type="button"
                              variant="outline"
                              disabled={disabled}
                              onClick={() => onModeChange('manual')}
                            >
                              {uiText("未找到原支出，手工声明退款", "Original expense missing? Record a manual refund")}
                            </Button>
                          </>
                        )}
                        {mode === 'manual' && (
                          <>
                            <p data-refund-manual className="text-tiny text-ink-3">
                              {uiText("手工声明退款：未关联原支出，未核验额度。", "Manual refund. No linked expense or verified limit.")}
                            </p>
                            <Button
                              type="button"
                              variant="outline"
                              disabled={disabled}
                              onClick={() => onModeChange('linked')}
                            >
                              {uiText("返回原支出关联", "Back to original expense match")}
                            </Button>
                          </>
                        )}
                        {readbackMissing && (
                          <div data-refund-readback-missing>
                            <Banner tone="warn">{uiText("已保存，关联状态待核对。请重试读取。", "Saved. Reload to verify the match.")}</Banner>
                            <Button
                              type="button"
                              variant="outline"
                              onClick={() => {
                                void onReloadQueue()
                              }}
                            >
                              {uiText("重试读取关联", "Reload match")}
                            </Button>
                          </div>
                        )}
                      </>
                    )}
                  </>
  )
}
