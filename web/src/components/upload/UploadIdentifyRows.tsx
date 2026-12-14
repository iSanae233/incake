import { useState } from 'react'

import { monthApi } from '../../api/months'
import { publicErrorMessage } from '../../api/errors'
import { useI18n, type Translate } from '../../i18n'
import { uploadReadState } from './uploadLanguage'
import type { EnrichSummary, IdentifyFile, UploadOriginal } from '../../api/types'
import { RemoveOriginal } from './OriginalActions'

import { Banner } from '../layout/Banner'

import { Badge } from '../ui/badge'
import { Button } from '../ui/button'

import { navigate } from '../../router'

import { unreadable, isBill, setupFieldHref } from './uploadModel'
export function IdentifyRow({ month, f, canReupload, onReupload, hideDetail, onChanged, sourceAccountId }: {
  month: string
  f: IdentifyFile
  sourceAccountId?: string

  canReupload: boolean
  onReupload: () => void

  hideDetail?: boolean

  onChanged: (changed: boolean) => void
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  const [fail, setFail] = useState<string | null>(null)
  const bad = unreadable(f)
  const act = f.reason.action

  const soft = !isBill(f)

  const del = ({ name, version }: UploadOriginal) => {
    setBusy(true); setFail(null)
    monthApi.deleteUpload(month, name, version)
      .then(() => onChanged(true))
      .catch(error => setFail(publicErrorMessage(error, t('删除未完成，请重试。', 'Deletion incomplete. Retry.'))))
      .finally(() => setBusy(false))
  }

  return (
    <div data-identify-row data-reason={f.reason.code} data-role={f.role}
         className={`rounded-input ${bad ? `${soft ? 'bg-warn-bg' : 'bg-neg-bg'} px-3 pb-3` : 'px-1'}`}>
      <div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 py-2">
        <span className="min-w-0 flex-1 text-sm text-ink [overflow-wrap:anywhere]">{f.name}</span>
        {f.enrich && (
          <span className="shrink-0 text-min text-ink-3">{shotCount(f.enrich, t)}</span>
        )}
        <Badge variant={bad ? (soft ? 'warn' : 'bad') : 'ok'}>
          {uploadReadState(f.reason.code, t)}
        </Badge>
      </div>
      {bad && !hideDetail && (
        <p className={`m-0 text-sm ${soft ? 'text-warn' : 'text-neg'}`}>{f.reason.detail}</p>
      )}
      {bad && (act === 'update_password' || act === 'reupload') && (
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          {act === 'update_password' && (
            <Button size="sm"
                    onClick={() => navigate(setupFieldHref(sourceAccountId || f.reason.channel))}>
              {t('更新密码', 'Update password')}
            </Button>
          )}
          {act === 'reupload' && canReupload && (
            <Button size="sm" disabled={busy} onClick={onReupload}>
              {t('重新上传', 'Upload again')}
            </Button>
          )}
          {act === 'reupload' && <details className="text-min text-ink-3">
            <summary className="min-h-8 w-fit cursor-pointer content-center">{t('资料详情', 'File details')}</summary>
            <RemoveOriginal month={month} file={f} disabled={busy} onConfirm={del} />
          </details>}
        </div>
      )}
      {fail && <p className="mt-1.5 mb-0 text-tiny text-neg">{fail}</p>}
      {f.notice && (
        <div className={bad ? 'mt-2.5' : 'mb-2'}>
          <Banner tone="warn">{f.notice}</Banner>
        </div>
      )}
    </div>
  )
}

function shotCount(e: NonNullable<IdentifyFile['enrich']>, t: Translate): string {
  return t(`读出 ${e.items} 条`, `${e.items} read`)
    + (e.partial ? t(`，略过不完整记录 ${e.partial} 条`, `, ${e.partial} incomplete records skipped`) : '')
    + (e.unreadable ? t(`，无法读取 ${e.unreadable} 条`, `, ${e.unreadable} unreadable`) : '')
}

export function EnrichHead({ source, name, s }: {
  source: string
  name: string
  s: EnrichSummary
}) {
  const { t } = useI18n()
  if ((source === 'wechat_bill' || source === 'alipay_bill')) {
    const count = (value: number | undefined) => value ?? '—'
    return (
      <div data-enrich-head data-source={source}
           className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 px-1 py-2">
        <span className="min-w-0 truncate text-sm font-bold text-ink">{source === 'alipay_bill' ? t('支付宝账单辅助信息', 'Alipay statement matches') : t('微信账单辅助信息', 'WeChat statement matches')}</span>
        <div className="min-w-0 space-y-1 text-min text-ink-3">
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            <span>{t('参与匹配的钱包记录', 'Wallet records checked')} {count('wallet_rows' in s ? s.wallet_rows : undefined)}</span>
            <span>{t('钱包未使用', 'Unmatched wallet records')} {count('unmatched_wallet' in s ? s.unmatched_wallet : undefined)}</span>
            <span>{t('钱包歧义', 'Ambiguous wallet matches')} {count('ambiguous_wallet' in s ? s.ambiguous_wallet : undefined)}</span>
          </div>
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            <span>{t('银行记录', 'Bank records')} {count('bank_rows' in s ? s.bank_rows : undefined)}</span>
            <span>{t('已匹配', 'Matched')} {count('matched' in s ? s.matched : undefined)}</span>
            <span>{t('未匹配', 'Unmatched')} {count('unmatched' in s ? s.unmatched : undefined)}</span>
            <span>{t('歧义', 'Ambiguous')} {count('ambiguous' in s ? s.ambiguous : undefined)}</span>
          </div>
        </div>
        {'target_month_unresolved' in s && s.target_month_unresolved === true && (
          <p className="m-0 basis-full text-sm text-warn">{t('目标月份尚未确定。', 'The statement month is unverified.')}</p>
        )}
      </div>
    )
  }
  if (source === 'wechathk_shots' && 'status' in s && s.status === 'ocr_unavailable') {
    return (
      <div data-enrich-head data-source={source} data-status={s.status}
           className="rounded-input bg-warn-bg px-3 pb-3">
        <div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 py-2">
          <span className="min-w-0 flex-1 truncate text-sm font-bold text-ink">{name}</span>
          <Badge variant="warn">{uploadReadState(s.status, t)}</Badge>
        </div>
        {s.detail && <p className="m-0 text-sm text-warn">{s.detail}</p>}
      </div>
    )
  }
  if (source === 'wechathk_shots' && 'status' in s) {
    return (
    <div data-enrich-head data-source={source} data-status={s.status}
         className="flex min-h-14 flex-wrap items-center gap-x-3 px-1 py-2">
      <span className="min-w-0 truncate text-sm font-bold text-ink">{name}</span>
      <div className="flex min-w-0 flex-wrap gap-x-3 gap-y-1 text-min text-ink-3">
        <span>{t('识别出 ' + (s.in_month ?? '—') + ' 条（去重后）', 'Unique records: ' + (s.in_month ?? '—'))}</span>
        <span>{t('贴上', 'Matched')} {s.matched ?? '—'}</span>
        <span>{t('未配对', 'Unmatched')} {s.unmatched ?? '—'}</span>
      </div>
    </div>
    )
  }
  return (
    <div data-enrich-head data-source={source}
         className="flex min-h-14 flex-wrap items-center gap-x-3 px-1 py-2">
      <span className="min-w-0 truncate text-sm font-bold text-ink">{t('辅助单据统计', 'Supporting document counts')}</span>
      <span className="text-min text-ink-3">{t('此来源统计暂无法展示', 'Counts unavailable for this source')}</span>
    </div>
  )
}
