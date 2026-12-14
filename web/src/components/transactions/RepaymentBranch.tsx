import type { CardRepaymentCandidate, QueueActions, RepaymentDecision } from '../../api/types'
import { RepaymentFields } from '../RepaymentFields'

 
export function RepaymentBranch({ value: repayment, candidates, actions, disabled, fieldError, onChange, onAddInterest }: {
 value: RepaymentDecision | null; candidates?: CardRepaymentCandidate[]; actions: QueueActions; disabled: boolean; fieldError: (field: string) => string | null; onChange: (value: RepaymentDecision) => void; onAddInterest: () => void
}) {
 const repaymentLiabilityExists = (account: string) => actions.repayment_accounts.some(candidate => candidate.account === account)
 const interestAccountExists = (account: string) => actions.interest_accounts.some(candidate => candidate.account === account)

  return (<RepaymentFields
                    value={
                      repayment
                        ? ({
                            ...repayment,
                            liability_account: repaymentLiabilityExists(repayment.liability_account)
                              ? repayment.liability_account
                              : '',
                            ...('interest_account' in repayment
                              ? {
                                  interest_account: interestAccountExists(
                                    repayment.interest_account
                                  )
                                    ? repayment.interest_account
                                    : ''
                                }
                              : {})
                          } as RepaymentDecision)
                        : null
                    }
                    actions={actions} candidates={candidates}
                    disabled={disabled}
                    fieldError={(field) => fieldError(field)}
                    onChange={onChange}
                    onAddInterest={onAddInterest}
                  />
  )
}
