











































import { useI18n } from "../i18n"
import { Amount } from './Amount'
import { ROOT_SIGN_FLIP } from '../api/labels'
import type { AccountBalance, BalancesResp } from '../api/types'

 
const HOME = 'CNY'





function present(v: number, flip: boolean): number {
  if (!flip || v === 0) return v
  return -v
}

 
function rowOf(bal: BalancesResp, account: string): AccountBalance | undefined {
  return bal.accounts[account]
}



function isPartial(r: AccountBalance): boolean {
  return (r.cny_missing?.length ?? 0) > 0
}

 
const PARTIAL_NOTE = '含未折算币种'
 
const UNCONVERTED = '未折算'



const NODE = { size: 'min', tone: 'none', className: 'text-ink', overflow: 'scroll' } as const









export function BalanceAmount({ account, root, bal, emptyCurrency = HOME }: {
  emptyCurrency?: string
  account: string
   
  root: string
  bal: BalancesResp | null
}) {
  const { t } = useI18n()
  if (!bal) return null
  const flip = ROOT_SIGN_FLIP.has(root)
  const r = rowOf(bal, account)

   
  if (!r || !Object.keys(r.ccy).length) return <Amount {...NODE} value={0} ccy={emptyCurrency} />

  const ccys = Object.keys(r.ccy)

   
   
  if (ccys.length > 1) {
    return (
      <Amount {...NODE} value={present(r.cny, flip)} ccy={HOME} approx
              sub={isPartial(r)
                ? t(`${ccys.length} 种货币，${PARTIAL_NOTE}`, `${ccys.length} currencies, partially converted`)
                : t(`${ccys.length} 种货币`, `${ccys.length} currencies`)} />
    )
  }

  const c = ccys[0]!
  const v = r.ccy[c]!
   
  if (c === HOME) return <Amount {...NODE} value={present(v, flip)} ccy={c} />

   
  const cny = r.cny_by_ccy[c]
  const noRate = cny === null || cny === undefined
  return (
    <Amount {...NODE} value={present(v, flip)} ccy={c}
            sub={noRate ? t(UNCONVERTED, 'Unconverted') : undefined}
            subValue={noRate ? undefined : present(cny, flip)}
            subCcy={HOME} subApprox />
  )
}










export function CcyBreakdown({ account, root, bal }: {
  account: string
  root: string
  bal: BalancesResp | null
}) {
  const { t } = useI18n()
  if (!bal) return null
  const r = rowOf(bal, account)
  if (!r) return null
  const ccys = Object.keys(r.ccy)
  if (ccys.length < 2) return null
  const flip = ROOT_SIGN_FLIP.has(root)

  return (
    <ul className="m-0 list-none py-0.5 pl-4">
      {ccys.map((c) => {
        const cny = r.cny_by_ccy[c]
        return (
          <li key={c} className="flex items-baseline gap-x-3 py-0.5">
            <span className="w-10 shrink-0 text-min text-ink-2">{c}</span>
            {

}
            <span className="ml-auto flex min-w-0 flex-wrap items-baseline justify-end gap-x-2">
              <Amount value={present(r.ccy[c]!, flip)} size="min" tone="none"
                      align="none" overflow="scroll" className="text-ink" />
              {c === HOME ? null
                : cny === null || cny === undefined
                  ? <span className="text-tiny text-ink-3">{t(UNCONVERTED, 'Unconverted')}</span>
                  : <Amount value={present(cny, flip)} ccy={HOME} approx
                            size="tiny" tone="none" align="none" overflow="scroll"
                            className="text-ink-3" />}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

 
export function BalanceBasisNote({ bal, className = '' }: {
  bal: BalancesResp | null
  className?: string
}) {
  const { t } = useI18n()
  if (!bal) return null
  const edition = bal.issued_archive
    ? t(`另有正式版 ${bal.issued_archive}`, `Issued version ${bal.issued_archive} available`)
    : bal.basis === 'live' && bal.issued_archive === null
      ? bal.closed ? t('本月已结账', 'Period closed') : t('本月未结账', 'Period open')
      : null
  return (
    <p className={`m-0 flex flex-wrap gap-x-3 gap-y-1 text-tiny leading-notes text-ink-3 ${className}`}>
      <span>{t('现行账簿余额截至', 'Current ledger balance as of')} {bal.as_of}</span>
      {edition && <span>{edition}</span>}
      {bal.unconvertible?.length > 0 && (
        <span>{bal.unconvertible.join(t('、', ', '))} {t('未折算', 'not converted')}</span>
      )}
    </p>
  )
}
