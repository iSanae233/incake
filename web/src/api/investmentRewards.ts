import { cachedJson, requestJson } from './transport'
import { ApiError } from './errors'
import { acceptRead, invalidateReadPaths } from './readCache'
import { monthsPath, monthNavigationPath, monthPath, monthReviewIssuesPath } from './months'

export type RewardKind = 'cash_rebate_purchase' | 'noncash_reward'
export type RewardFunding = 'self_funded' | 'noncash_reward'


export interface InvestmentRewardEvent {
  id: string
  label: string
  date: string
  kind: RewardKind
  currency: string
  amount: string
  symbol?: string | null
  quantity?: string | null
  can_confirm: boolean
  income_account?: string | null
  income_accounts?: { account: string; name: string }[]
}

export interface InvestmentRewardReview {
  month: string
  read_only: boolean
  posting_required?: boolean
  events: InvestmentRewardEvent[]
  candidates: {
    id: string; date: string; settlement_date: string; symbol: string; quantity: string
    amount: string; currency: string; status: 'pending_evidence' | 'ambiguous' | 'identified' | 'ordinary'
    detail: string; event_id?: string | null
    funding_options?: {
      income_accounts: { account: string; name: string }[]
      self_funded?: { eligible: boolean; detail: string; href?: string | null; label?: string }
    }
    funding_basis?: { eligible: boolean; available: string }
    funding_kind?: RewardFunding
  }[]
  programs: { id: string; label: string; kind: RewardKind; start_month: string; end_month?: string | null; source_event_id?: string | null }[]
  issues: { code: string; detail: string; candidate_ids: string[]; event_id?: string | null }[]
}

export function fundingConfirmed(review: InvestmentRewardReview, candidateId: string, kind: RewardFunding) {
  const candidate = review.candidates.find(item => item.id === candidateId)
  return Boolean(candidate && !candidate.funding_options && (candidate.funding_kind === kind
    || (kind === 'self_funded' && !candidate.funding_kind && candidate.funding_basis?.eligible === true)))
}

export const investmentRewardPath = (month: string) => '/api/investment-rewards/' + month

export const investmentRewards = {
  review: (month: string) => cachedJson(investmentRewardPath(month), raw => rewardReview(raw, month)),
  reread: (month: string) => {
    const path = investmentRewardPath(month)
    invalidateReadPaths(path)
    return cachedJson(path, raw => rewardReview(raw, month))
  },
  confirm: async (month: string, event: InvestmentRewardEvent, endMonth: string, income: string) => {
    const path = investmentRewardPath(month)
    const raw = await requestJson<InvestmentRewardReview>(path + '/programs', {
      method: 'POST',
      body: JSON.stringify({ event_id: event.id, kind: event.kind, confirmed: true, end_month: endMonth || null,
        ...(income ? { income_account: income } : {}) }),
    })
    return acceptRewardReview(month, raw)
  },
  confirmFunding: async (month: string, candidateId: string, decision: {
    kind: 'self_funded'
  } | {
    kind: 'noncash_reward'; source: string; income_account: string
  }) => {
    const raw = await requestJson<InvestmentRewardReview>(investmentRewardPath(month) + '/funding', {
      method: 'POST',
      body: JSON.stringify({ candidate_id: candidateId, ...decision }),
    })
    const result = rewardReview(raw, month)
    if (!fundingConfirmed(result, candidateId, decision.kind)) {
      throw new ApiError(502, '确认结果不完整，请重新读取购股资金。')
    }
    return acceptRewardReview(month, result)
  },
}

function acceptRewardReview(month: string, raw: unknown) {
  const result = rewardReview(raw, month)
  const path = investmentRewardPath(month)
  invalidateReadPaths(path)
  acceptRead(path, result)
  invalidateInvestmentMonth(month)
  return result
}

export function invalidateInvestmentMonth(month: string) {
  invalidateReadPaths(monthsPath, key => key === monthsPath || key === monthNavigationPath || key === monthPath(month) || key === monthReviewIssuesPath(month))
}

function rewardReview(raw: unknown, month: string) {
  const result = raw as InvestmentRewardReview | null
  if (result?.month !== month || typeof result.read_only !== 'boolean' ||
    !Array.isArray(result.events) || !Array.isArray(result.candidates) ||
    !Array.isArray(result.programs) || !Array.isArray(result.issues)) {
    throw new ApiError(502, '本月活动依据读取不完整。')
  }
  return result
}
