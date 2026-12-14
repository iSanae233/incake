import { useRef, useState, type ReactNode, type RefObject } from 'react'
import type { OperationType } from '../../api/correctionTypes'
import type { VoucherRef } from '../../api/contracts/voucherReference'
import type { VoucherProjectionQuery } from '../../api/corrections'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { VoucherAdjustmentDialog } from './VoucherAdjustmentDialog'

export interface VoucherEntryProps {
  reference?: VoucherRef
  entryId?: string
  month?: string
  source?: string
  projection?: VoucherProjectionQuery
  label?: ReactNode
  onChanged?: () => void
  edit?: boolean
  action?: OperationType
  className?: string
  disabled?: boolean
}
export interface VoucherDetailsProps {
  closeRequest: RefObject<(() => void) | null>
  reference: VoucherRef
  initialEdit: boolean
  initialAction?: OperationType
  onChanged?: () => void
  onClose: () => void
  onBusy: (busy: boolean) => void
  onAdjust: (reference: VoucherRef) => void
}
type DetailsRenderer = (props: VoucherDetailsProps) => ReactNode

 
export function VoucherEntryButton(props: VoucherEntryProps & { renderDetails: DetailsRenderer }) {
  return <EntryButton {...props} />
}



export function VoucherAdjustmentButton(props: Omit<VoucherEntryProps, 'edit' | 'action'>) {
  return <EntryButton {...props} edit />
}

function EntryButton({
  reference,
  entryId,
  month,
  source,
  projection,
  label = '查看凭证',
  onChanged,
  edit = false,
  action,
  className,
  disabled,
  renderDetails
}: VoucherEntryProps & { renderDetails?: DetailsRenderer }) {
  const [open, setOpen] = useState(false),
    [locked, setLocked] = useState(false)
  const closeRequest = useRef<(() => void) | null>(null)
   
  const ordinaryEdit =
    !renderDetails ||
    (edit &&
      (!action ||
        ['manual_update', 'bill_override', 'queue_decisions', 'adjustment_update'].includes(
          action
        )))
  const [adjusting, setAdjusting] = useState(ordinaryEdit)
  const [adjustReference, setAdjustReference] = useState(reference)
  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className={className}
        disabled={disabled}
        onClick={() => {
          setAdjustReference(reference)
          setAdjusting(ordinaryEdit)
          setOpen(true)
        }}
      >
        {label}
      </Button>
      <Dialog
        open={open}
        onOpenChange={(next, event) => {
          if (locked || (!next && closeRequest.current)) {
            event.cancel()
            if (!locked) closeRequest.current?.()
          } else setOpen(next)
        }}
      >
        {open &&
          (adjusting || !reference ? (
            <VoucherAdjustmentDialog
              reference={adjustReference}
              entryId={entryId}
              month={month}
              source={source}
              projection={projection}
              closeRequest={closeRequest}
              onBusy={setLocked}
              onChanged={onChanged}
              onClose={() => setOpen(false)}
            />
          ) : (
            renderDetails?.({
              reference,
              onChanged,
              closeRequest,
              initialEdit: edit,
              initialAction: action,
              onAdjust: (ref) => {
                setAdjustReference(ref)
                setAdjusting(true)
              },
              onBusy: setLocked,
              onClose: () => setOpen(false)
            })
          ))}
      </Dialog>
    </>
  )
}
