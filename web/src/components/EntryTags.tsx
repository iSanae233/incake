

















import { REVERSAL_TAG, REVERSAL_WHY, TAG_CN, reversalCn, reversalParts } from '../api/labels'
import { Badge } from './ui/badge'
import { VoucherChip } from './VoucherChip'



function hasReversal(tags: string): boolean {
  return splitTags(tags).some((t) => t.replace(/^#/, '') === REVERSAL_TAG)
}

function splitTags(tags: string): string[] {
  return (tags || '').split(/\s+/).filter(Boolean)
}

function tagCn(t: string): string | undefined {
  return TAG_CN[t.replace(/^#/, '')]
}




export function tagText(tags: string): string {
  return splitTags(tags)
    .map((t) => (t.replace(/^#/, '') === REVERSAL_TAG ? reversalCn() : tagCn(t)))
    .filter(Boolean)
    .join(' ')
}






export function EntryTags({ tags, counterpartVoucher }: {
  tags: string
  counterpartVoucher?: string | null
}) {
  const all = splitTags(tags)
  const rest = all.filter((t) => t.replace(/^#/, '') !== REVERSAL_TAG).map(tagCn).filter(Boolean)
  const reversal = hasReversal(tags)
  if (!reversal && !rest.length) return <>—</>
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {reversal && (
        <Badge variant="mut" title={REVERSAL_WHY}>
          {
}
          {(() => {
            const { before, voucher, after } = reversalParts(counterpartVoucher)
            return voucher
              ? <>{before}<VoucherChip>{voucher}</VoucherChip>{after}</>
              : before
          })()}
        </Badge>
      )}
      {rest.length > 0 && (
        <span className="text-ink-2">{rest.join(' ')}</span>
      )}
    </span>
  )
}
