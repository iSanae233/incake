import type {
  AccountGroup,
  Decision,
  QueueGroup,
  RefundCandidatesResp,
  RefundOriginalRef
} from '../../api/types'

export const sameOriginal = (
  a: RefundOriginalRef | null | undefined,
  b: RefundOriginalRef | null | undefined
) =>
  !!a &&
  !!b &&
  a.month === b.month &&
  a.entry_id === b.entry_id &&
  a.basis_revision === b.basis_revision

export function refundNeedsReview(g: QueueGroup): boolean {
  return !!g.decision.refund?.original && g.saved_original?.valid === false
}

export type Branch =
  | 'one_time_expense'
  | 'category'
  | 'transfer'
  | 'repayment'
  | 'external'
  | 'durable'
  | 'prepaid'
  | 'refund'
  | 'borrowing'
export function equalValue(left: unknown, right: unknown): boolean {
  if (Object.is(left, right)) return true
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object') return false
  if (Array.isArray(left) || Array.isArray(right))
    return (
      Array.isArray(left) &&
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((v, i) => equalValue(v, right[i]))
    )
  const a = left as Record<string, unknown>,
    b = right as Record<string, unknown>
  return (
    Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every((k) => Object.hasOwn(b, k) && equalValue(a[k], b[k]))
  )
}
export const projection = (g: QueueGroup) => ({
  decision: g.decision,
  rule: g.rule_classification,
  covered: g.covered_by,
  sourceAccount: g.rows[0]?.counter_account,
  identityRecheck: g.identity_recheck?.code ?? null
})
export interface ReviewDraft {
  refundMode: 'linked' | 'manual'
  refundData: RefundCandidatesResp | null
  readbackMissing: boolean
  baseline: ReturnType<typeof projection>
  draft: Decision
  picked: Branch | null
  teach: boolean
  kw: string
  rawResidual: string | null
  rawPrepaidMonths: string | null
  epoch: number
  dirty: boolean
  conflict: boolean
  saved: boolean
  acceptedEpoch: number | null
}
export function newDraft(g: QueueGroup, epoch = 0): ReviewDraft {
  return {
    baseline: projection(g),
    draft: g.decision,
    picked: null,
    refundMode: g.decision.refund && !g.decision.refund.original ? 'manual' : 'linked',
    refundData: null,
    readbackMissing: false,
    teach: Boolean(g.decision.add_rule?.length),
    kw: g.decision.add_rule?.[0] ?? '',
    rawResidual: null,
    rawPrepaidMonths: null,
    epoch,
    dirty: false,
    conflict: false,
    saved: false,
    acceptedEpoch: null
  }
}
 
export function reconcileDraft(entry: ReviewDraft, g: QueueGroup, readbackComplete: boolean) {
  if (readbackComplete && entry.acceptedEpoch === entry.epoch) {
    const original = entry.draft.refund?.original
    if (
      original &&
      (!sameOriginal(original, g.decision.refund?.original) ||
        !sameOriginal(original, g.saved_original?.original))
    ) {
      entry.readbackMissing = true
      return
    }
    const saved = !(g.identity_recheck && !g.resolved) && (!original || (g.resolved && g.saved_original?.valid === true))
    Object.assign(entry, newDraft(g, entry.epoch), { saved, refundData: entry.refundData })
  } else if (!equalValue(entry.baseline, projection(g))) {
    if (entry.dirty) entry.conflict = true
    else Object.assign(entry, newDraft(g, entry.epoch), { refundData: entry.refundData })
  } else entry.conflict = false
}
export function categoryGroups(g: QueueGroup): AccountGroup[] {
  const groups: AccountGroup[] = []
  for (const candidate of g.actions.category_accounts) {
    let bucket = groups.find((v) => v.side === candidate.side && v.cn_l1 === candidate.cn_l1)
    if (!bucket) {
      bucket = { side: candidate.side, cn_l1: candidate.cn_l1, rows: [] }
      groups.push(bucket)
    }
    bucket.rows.push({
      account: candidate.account,
      cn_l1: candidate.cn_l1,
      cn_l2: candidate.name,
      side: candidate.side
    })
  }
  return groups
}

 
export function decisionErrorField(field: string | null | undefined, entryId: string, allowUnscoped = false): string | null {
  if (!field) return null
  const local = field.replace(/^operations\.\d+\./, '').replace(/^changes\.decision\./, '')
  for (const prefix of [`decisions.${entryId}.`, `${entryId}.`]) {
    if (local.startsWith(prefix)) return local.slice(prefix.length)
  }
  return allowUnscoped ? local : null
}
