import { useRef } from 'react'
import { useViewState } from '../api/useRead'
import { useI18n } from '../i18n'
import { localMonth, MONTH_RE, rangeError, type MonthRange, type PeriodMode } from '../lib/datePeriod'
import { navigate, useQueryParam } from '../router'

type Selection = MonthRange & { asof: string }



export function useMonthSelection(viewKey: string) {
  const { t } = useI18n()
  const current = localMonth()
  const [stored, store] = useViewState<Selection>(viewKey, { from: current, to: current, asof: '' })
  const beforeChange = useRef<() => void>(() => {})
  const urlMonth = useQueryParam('month')
  const urlFrom = useQueryParam('from')
  const urlTo = useQueryParam('to')
  const urlVersion = useQueryParam('asof')
  const linkedMonth = urlMonth && MONTH_RE.test(urlMonth) ? urlMonth : null
  const linkedRange = urlFrom !== null || urlTo !== null
  const linked = linkedRange || urlMonth !== null || urlVersion !== null
  const selection = linkedRange ? { from: urlFrom ?? '', to: urlTo ?? '', asof: '' }
    : linked ? { from: urlMonth ?? current, to: urlMonth ?? current, asof: urlVersion ?? '' }
      : stored
  const { from, to, asof } = selection
  const mode: PeriodMode = from === to ? 'month' : 'range'
  const month = mode === 'month' ? from : ''
  const error = rangeError(from, to, t)
  const change = (next: Selection) => {
    if (next.from === from && next.to === to && next.asof === asof) return
    beforeChange.current()
    store(next)
    if (!linked) return
    const params = new URLSearchParams(window.location.search)
    params.delete('month'); params.delete('from'); params.delete('to'); params.delete('asof')
    if (next.from === next.to) params.set('month', next.from)
    else { params.set('from', next.from); params.set('to', next.to) }
    if (next.asof) params.set('asof', next.asof)
    navigate(window.location.pathname + '?' + params, { keepScroll: true })
  }
  const setRange = (first: string, last: string) => change({ from: first, to: last, asof: from === first && to === last ? asof : '' })
  const setArchive = (archive: string) => change({ from, to, asof: archive })
  return { from, to, asof, mode, month, error, linkedMonth, setRange, setArchive, beforeChange }
}
