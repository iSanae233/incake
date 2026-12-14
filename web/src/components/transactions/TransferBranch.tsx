import { useI18n } from "../../i18n"
import type { QueueActions, QueueGroup } from '../../api/types'
import { TRANSFER_EVIDENCE_STATE_CN } from '../../api/labels'
import { TransferPicker } from '../TransferPicker'
import { Field } from '../Field'

 
export function TransferBranch({ value, cardPayment, savedAccount, candidates, evidence, currency, direction, sourceAccount, accepted, disabled, error, onPick }: {
 value: string; cardPayment?: boolean; savedAccount: string | null | undefined; candidates: QueueActions['transfer_accounts']; evidence: QueueGroup['transfer_evidence']; currency?: string; direction: QueueActions['direction']; sourceAccount: QueueActions['source_account']; accepted: boolean; disabled: boolean; error?: string; onPick: (account: string) => void
}) {
  const { t: uiText } = useI18n()
  const suggestedAccount = candidates.find(candidate => candidate.account === evidence?.suggested_account)
  return (<>
                    {candidates.length === 0 && (
                      <p className="text-tiny text-ink-3">{uiText("没有可用的资金账户，请核对账户设置。", "No funding accounts available. Check account settings.")}</p>
                    )}
                    <Field label={cardPayment ? uiText("还款来源", "Payment from") : uiText("对方账户", "Other account")} error={error}>
                      <TransferPicker
                        accounts={candidates}
                        value={candidates.some(candidate => candidate.account === value) ? value : ''}
                        currency={currency}
                        direction={direction}
                        sourceAccount={sourceAccount}
                        disabled={disabled}
                        onPick={onPick}
                      />
                    </Field>
                    {value && value !== savedAccount ? (
                      <p className="mt-1 mb-0 text-tiny text-ink-3">
                        {accepted
                          ? uiText("当前选择已保存，配对状态待读取。", "Selection saved. Loading match status.")
                          : uiText("当前选择尚未保存。", "Selection not saved.")}
                      </p>
                    ) : !value && !savedAccount ? !cardPayment && (
                      <p className="mt-1 mb-0 text-tiny text-ink-3">{uiText("请选择对方账户。", "Select the other account.")}</p>
                    ) : (
                      evidence && (
                        <div className="mt-1 space-y-1 text-tiny text-ink-3">
                          <p className="m-0">{uiText("已保存决定的配对状态：", "Saved match status: ")}{TRANSFER_EVIDENCE_STATE_CN[evidence.state]}</p>
                          {evidence.detail && <p className="m-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{evidence.detail}</p>}
                          {suggestedAccount?.name && <p className="m-0 [overflow-wrap:anywhere]">{uiText("建议账户：", "Suggested account: ")}{suggestedAccount.name}</p>}
                        </div>
                      )
                    )}
                  </>
  )
}
