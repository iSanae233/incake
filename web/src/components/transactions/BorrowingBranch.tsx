import type { Decision, QueueNamedAccount } from '../../api/types'
import { IncomingDecisionFields } from '../IncomingDecisionFields'

export function BorrowingBranch({ candidates, value, disabled, fieldError, onChange, onCreate }: {
 candidates: QueueNamedAccount[]; value: Decision['borrowing']; disabled: boolean; fieldError: (field: string) => string | null; onChange: (value: NonNullable<Decision['borrowing']>) => void; onCreate?: () => void
}) {
 return <IncomingDecisionFields kind="borrowing" candidates={candidates} target={value?.liability_account ?? ''} note={value?.note ?? ''} disabled={disabled} fieldError={fieldError} onChange={(liability_account, note) => onChange({ liability_account, note })} onCreate={onCreate}/>
}

export function RefundDeclaration({ candidates, value, disabled, fieldError, onChange }: {
 candidates: QueueNamedAccount[]; value: Decision['refund']; disabled: boolean; fieldError: (field: string) => string | null; onChange: (value: NonNullable<Decision['refund']>) => void
}) {
 return <IncomingDecisionFields kind="refund" candidates={candidates} target={value?.account ?? ''} note={value?.note ?? ''} disabled={disabled} fieldError={fieldError} onChange={(account, note) => onChange({ account, note })}/>
}
