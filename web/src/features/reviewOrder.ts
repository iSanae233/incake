import type { QueueGroup } from '../api/types'

const DIRECTIONS = [
  { key: 'out', title: '付款', english: 'Payments' },
  { key: 'in', title: '收款', english: 'Receipts' },
  { key: 'unknown', title: '方向待核对', english: 'Check direction' },
] as const
const REASONS = ['uncategorized', 'durable-confirm', 'confirm']

export function queueSections(groups: QueueGroup[]) {
  return DIRECTIONS.map((direction) => {
    const rows = groups.filter((group) => {
      const value = group.actions?.direction
      return direction.key === 'unknown' ? value !== 'out' && value !== 'in' : value === direction.key
    })
    const reasons = [...REASONS, ...new Set(rows.map((group) => group.reason).filter((reason) => !REASONS.includes(reason)))]
    return { ...direction, sections: reasons.map((reason) => ({ reason, groups: rows.filter((group) => group.reason === reason) }))
      .filter((section) => section.groups.length > 0) }
  }).filter((direction) => direction.sections.length > 0)
}

export function queueVisualOrder(groups: QueueGroup[]) {
  return queueSections(groups).flatMap((direction) => direction.sections.flatMap((section) => section.groups))
}
