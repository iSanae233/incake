import type { AccountGroup, ExternalPurposeDecision } from '../../api/types'
import { ExternalPurposeFields } from '../ExternalPurposeFields'

 
export function ExternalBranch({ value, expenseAccounts, disabled, fieldError, onChange }: {
 value: ExternalPurposeDecision | null | undefined; expenseAccounts: AccountGroup[]; disabled: boolean; fieldError: (field: string) => string | null; onChange: (value: ExternalPurposeDecision) => void
}) {
 const externalAccountExists = (account: string) => expenseAccounts.some(group => group.rows.some(candidate => candidate.account === account))

  return (<ExternalPurposeFields
                    value={
                      value
                        ? {
                            ...value,
                            account: externalAccountExists(value.account)
                              ? value.account
                              : ''
                          }
                        : null
                    }
                    groups={expenseAccounts}
                    disabled={disabled}
                    fieldError={(field) => fieldError(field)}
                    onChange={onChange}
                  />
  )
}
