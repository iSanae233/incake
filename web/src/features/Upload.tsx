import { readContext } from '../api/readCache'
import {useUploadData} from '../hooks/upload/useUploadData'
import {ChannelRow,UnknownFileRow} from '../components/upload/UploadFileRows'
import { ManagedSources } from '../components/upload/ManagedSources'
import { CommunityImport } from '../components/upload/CommunityImport'
import {IdentifyRow,EnrichHead} from '../components/upload/UploadIdentifyRows'
import {EnrichRow} from '../components/upload/UploadEnrichment'
import {ROW,type UploadRecoveries,chanKey,fileOwnerId,unreadable,isBill,uploadSourceOwners,type Pickers,type HostedIdentify} from '../components/upload/uploadModel'
import { useEffect, useMemo, useRef } from 'react'

import type { IdentifyFile } from '../api/types'
import { PaymentReconciliationIssues, paymentDisplayedDetails } from '../components/PaymentReconciliationIssues'
import { useI18n } from '../i18n'
import { ChannelLogo } from '../components/ChannelLogo'
import { uploadGuide, uploadName } from '../components/upload/uploadLanguage'
import type { ExtractionSource, SourceDirectory } from '../api/sourceTypes'
import { MonthSourceStatus, recognitionStatus, type MonthSourceControls } from '../components/MonthSources'

import {
  Section, SectionBody, SectionHead, SECTION_GAP,
} from '../components/layout/Section'

import { Banner } from '../components/layout/Banner'
import { Button } from '../components/ui/button'
import { focusNavigationAnchor } from '../lib/scroll'
import { BASE, navigate } from '../router'

export function UploadPage({
  month,
  embedded,
  onChanged,
  onRecoveries,
  onConfigureSourceAccount,
  identify,
  scoped,
  sourceDirectory,
  sourceControls,
  sourceId,
  sourceFocusToken
}: {
  month: string
   
  embedded?: boolean
  




  onChanged?: (changed: boolean) => void
  onRecoveries?: (actions: UploadRecoveries) => void
  onConfigureSourceAccount?: () => void
  

  identify?: HostedIdentify
  scoped?: boolean
  sourceDirectory?: SourceDirectory | null
  sourceControls?: MonthSourceControls
  sourceId?: string | null
  sourceFocusToken?: number
}) {
  const { t } = useI18n()
  const uploadRoot = useRef<HTMLDivElement>(null)
  const {st,readError,readBusy,reload,err,ident,recheck,hosted,closed,chanNames,identBusy,touched,runIdentify}=useUploadData(month,!embedded,identify,onChanged)
  const recoveries = useMemo<UploadRecoveries>(() => {
    const rows = st?.enrichment.filter(row => row.upload?.recovery_action && row.upload.placement !== 'statement') ?? []
     
    return new Map(rows.flatMap(row => {
      const key = row.upload!.recovery_action!
      if (rows.some(other => other !== row && other.upload?.recovery_action === key)) return []
      return [[key, { label: uploadName(row, t), focus() {
        const target = [...(uploadRoot.current?.querySelectorAll<HTMLElement>('[data-enrich-row]') ?? [])]
          .find(node => node.dataset.uploadChannel === row.id)
        const disclosure = target?.closest('details')
        if (!disclosure || disclosure.closest('[inert]')) return
        disclosure.open = true
        const button = target?.querySelector<HTMLButtonElement>('[data-upload-new]')
        focusNavigationAnchor(button && !button.disabled ? button : disclosure.querySelector('summary'))
      } }] as const]
    }))
  }, [st, t])
  useEffect(() => {
    onRecoveries?.(recoveries)
    return () => onRecoveries?.(new Map())
  }, [recoveries, onRecoveries])
  useEffect(() => {
    if (!sourceId || !sourceDirectory || !st) return
    const target = [
      ...(uploadRoot.current?.querySelectorAll<HTMLElement>('[data-current-source]') ?? [])
    ].find((node) => node.dataset.currentSource === sourceId)
    if (!target) return
    const owner = target.closest<HTMLElement>('[data-source-upload-owner]')
    const source = sourceDirectory.sources.find((row) => row.id === sourceId)
    if (!source) return
    const disclosure = owner?.querySelector<HTMLDetailsElement>('[data-enrich-disclosure]')
    if (disclosure) disclosure.open = true
    const upload = source.status === 'missing' && source.kind !== 'online'
      ? owner?.querySelector<HTMLElement>('[data-upload-new]') : null
    const credentials = source.recovery_action === 'check_credentials'
      ? target.querySelector<HTMLElement>('[data-source-credentials]') : null
    const recovery = target.querySelector<HTMLElement>('[data-source-upload-recovery]')
    focusNavigationAnchor(upload ?? credentials ?? recovery ?? target)
  }, [sourceId, sourceDirectory?.revision, sourceFocusToken, st])
  const pickers = useRef<Pickers>(new Map())
  const billFiles = (ident?.files ?? []).filter(isBill)
  const shotFiles = (ident?.files ?? []).filter((f) => !isBill(f))
  const badFiles = billFiles.filter(unreadable)
  const blocked = ident ? ident.blocking : recheck

  const readNotice = readError !== undefined && (
    <Banner tone="bad" className="flex flex-wrap items-center gap-2">
      <span>{readError || t('本月上传状态读取失败。', 'Could not load this month’s upload status.')}
        {st && <> {t('显示上次读取的上传状态。', 'Showing the last loaded upload status.')}</>}
      </span>
      <Button type="button" size="sm" variant="outline" loading={readBusy} onClick={() => { void reload() }}>
        {t('重新读取上传状态', 'Reload upload status')}
      </Button>
    </Banner>
  )
  if (!st) {
    if (readNotice) return readNotice
    return <p className="m-0 py-10 text-center text-sm text-ink-3">{t("读取中…", "Loading…")}</p>
  }

  const sourceOwners = uploadSourceOwners(st, sourceDirectory)
  const sourcesByOwner = new Map<string, ExtractionSource[]>()
  for (const source of sourceDirectory?.sources ?? []) {
    const owner = sourceOwners.get(source.id)
    if (owner) sourcesByOwner.set(owner, [...sourcesByOwner.get(owner) ?? [], source])
  }
   
  const managed = st.managed_sources ?? []
  const sourceFor = (ch: typeof st.channels[number]) => managed.find(row =>
    row.account_id === ch.account_id && row.provider === ch.id && (!ch.currency || row.currency === ch.currency))
  const uploadable = st.channels.filter(ch => sourceFor(ch)?.can_upload !== false)
  const withoutUpload = managed.filter(row => !uploadable.some(ch => sourceFor(ch) === row))
  const received = uploadable.filter(channel => channel.uploaded)
  const awaiting = uploadable.filter(channel => !channel.uploaded)
  const methodsLocked = Boolean(closed || readError || readBusy || sourceControls?.locked)
  const channels = [...awaiting, ...received]
  const fileSources = (channel: typeof channels[number]) => sourcesByOwner.get(`file:${chanKey(channel)}`) ?? []
  const missing = awaiting.filter(channel => {
    const sources = fileSources(channel)
    return !sources.length || sources.some(source => source.required_for_close)
  })
  const statuses = received.flatMap(channel => {
    const sources = fileSources(channel)
    return sources.length === 1 ? [recognitionStatus(sources[0]!)] : []
  })
  const recognition = (['failed', 'stale', 'ready', 'current'] as const).flatMap(status => {
    const count = statuses.filter(value => value === status).length
    if (!count) return []
    if (status === 'failed') return [t(`${count} 个识别失败`, `${count} failed`)]
    if (status === 'stale') return [t(`${count} 个待更新`, `${count} need updating`)]
    if (status === 'ready') return [t(`${count} 个待识别`, `${count} awaiting processing`)]
    return [t(`${count} 个已识别`, `${count} processed`)]
  })
  const statements = st.enrichment.filter(row => row.upload?.placement === 'statement')
  const hasRecoveryEntry = sourceControls && sourceDirectory?.sources.some(source =>
    source.recovery_action === 'check_credentials' || recoveries.has(source.recovery_action ?? ''))
  const configureSourceAccount = !readBusy && readError === undefined && !awaiting.length && !statements.length && !hasRecoveryEntry
    ? onConfigureSourceAccount : undefined
  const billStatus = missing.length ? t(`还缺 ${missing.length} 个账户的账单`, 'Missing statements (' + missing.length + ')')
    : received.length ? t(`已收到 ${received.length} 个账户的账单`, 'Statements received (' + received.length + ')')
      : managed.length && !channels.length && !statements.length ? t('本月账户', 'Accounts this month')
      : statements.length || channels.length || !st.managed_sources && st.community_csv?.formats.length ? t('账单', 'Statements') : t('暂无账单账户', 'No accounts with statements')
   
   
  const rowFiles = new Map([
    ...channels.flatMap((c) => (c.file && c.can_upload !== false ? [c.file] : [])),
    ...st.enrichment.flatMap((e) => e.files)
  ].map(file => [file.name, file.version]))
  const canReupload = (file: IdentifyFile) => rowFiles.has(file.name) && rowFiles.get(file.name) === file.version
  const idMap = new Map((ident?.files ?? []).filter(canReupload).map(f => [f.name, f]))
   
  const enrichHeads = Object.entries(ident?.enrich ?? {})
   
  const ocrSaid = enrichHeads.some(
    ([id, s]) => id === 'wechathk_shots' && 'status' in s && s.status === 'ocr_unavailable'
  )
   
  const blockedWords = ident
    ? badFiles.length > 0
      ? t('还有 ' + badFiles.length + ' 份读不了', badFiles.length + ' files still unreadable')
      : ident.payment_reconciliation?.blocking
        ? t('支付凭证待补充', 'Supporting payment evidence needed')
        : t('识别未通过', 'Processing did not complete')
    : t('文件有变动，待重新识别', 'Files changed. Process them again.')
  const blockedGuide =
    badFiles.length > 0
      ? t('先处理标红的账单，再重新识别。', 'Resolve the flagged statements before processing again.')
      : ident?.payment_reconciliation?.blocking
        ? t('先处理支付凭证提示，再重新识别。', 'Resolve the payment evidence issues before processing again.')
        : t('先处理识别结果，再重新识别。', 'Resolve the processing issues before trying again.')
   
  const displayedDetails = paymentDisplayedDetails(ident?.payment_reconciliation)
  const reportDetailSaid = (f: IdentifyFile) => displayedDetails.has(f.reason.detail)
   
   
  const nextShown = !embedded && !closed
   
  const rerunAt = identify?.rerun ? `，再点上方「${identify.rerun}」` : ''
   
   
  const identShown = !scoped && (!hosted || Boolean(ident) || recheck)

  const auxiliary = st.enrichment.filter(row => row.upload?.placement !== 'statement')
   
   
  const rejected = st.unknown.filter(file => file.statement_error && file.version && channels.some(ch =>
    ch.community_csv && ch.statement_error === file.reason &&
    ch.existing_file?.name === file.name && ch.existing_file.version === file.version))
  const unknown = st.unknown.filter(file => !rejected.includes(file))
  const sourceStatus = (source: ExtractionSource) =>
    sourceDirectory && sourceControls ? (
      <MonthSourceStatus
        key={source.id}
        source={source}
        directory={sourceDirectory}
        controls={sourceControls}
        currentSummaryShown={channels.some(ch => ch.statement_summary && sourceOwners.get(source.id) === `file:${chanKey(ch)}`)}
        uploadRecovery={recoveries.get(source.recovery_action ?? '')}
      />
    ) : null
  const rowStatus = (owner: string) =>
    sourcesByOwner.get(owner)?.map(sourceStatus)
  const unmatchedSources = sourceDirectory?.sources.filter(source =>
    !sourceOwners.has(source.id) && !(source.channel_id === 'unknown' && source.kind === 'file'
      && !source.account_id && !source.selectable && !source.last_success && !source.last_attempt
      && source.files.length === 1 && rejected.some(file =>
        file.name === source.files[0] && file.name === source.label && file.reason === source.disabled_reason))
  ) ?? []

  return (
    <div ref={uploadRoot} className={SECTION_GAP}>
      <Section id="up-files">
        <SectionHead title={billStatus} meta={embedded ? recognition.join(t('，', ', ')) : month}>
          {configureSourceAccount && <Button type="button" size="sm" variant="outline" onClick={configureSourceAccount}>
            {t('配置账户', 'Configure accounts')}
          </Button>}
        </SectionHead>
        <SectionBody>
          {readNotice}
          {err && !scoped && <Banner tone="bad" className="mb-3">{err}</Banner>}
          <ManagedSources month={month} sources={withoutUpload} disabled={methodsLocked} onChanged={touched}/>
          {!st.managed_sources && !!st.community_csv?.formats.length && <CommunityImport month={month} formats={st.community_csv.formats}
            channels={channels} disabled={Boolean(readError || readBusy || sourceControls?.locked)} onChanged={touched} />}
          {channels.map((c) => (
            <div key={JSON.stringify([readContext(), month, chanKey(c)])} data-source-upload-owner className="group/statement-owner">
              {c.can_upload === false ? <div className="py-3">
                <strong>{c.name}</strong>
                <p className="m-0 text-sm text-warn">{c.statement_error ?? t('账单格式暂不可用，原记录已保留。', 'Statement format unavailable. Existing records are retained.')}</p>
              </div> : <ChannelRow
                month={month}
                ch={c}
                ident={c.file ? (idMap.get(c.file.name) ?? null) : null}
                pickers={pickers.current}
                onChanged={touched}
              />}
              {rowStatus(`file:${chanKey(c)}`)}
              {sourceFor(c) && <ManagedSources inline month={month} sources={[sourceFor(c)!]}
                disabled={methodsLocked} onChanged={touched}/>}
            </div>
          ))}
          {statements.map(row => (
            <div key={row.id} role="group" aria-label={uploadName(row, t)} data-source-upload-owner>
              <EnrichRow month={month} row={row} pickers={pickers.current} onChanged={touched} />
              {rowStatus(`enrich:${row.id}`)}
            </div>
          ))}
        </SectionBody>
      </Section>

      {auxiliary.length > 0 && (
        <Section id="up-enrich">
          <SectionHead title={t('辅助单据', 'Supporting documents')} meta={t('选传', 'Optional')}/>
          <SectionBody>
            {auxiliary.map(row => (
              <div key={row.id} data-source-upload-owner>
                <EnrichRow month={month} row={row} pickers={pickers.current} onChanged={touched}
                  statements={statements}/>
                {rowStatus(`enrich:${row.id}`)}
              </div>
            ))}
          </SectionBody>
        </Section>
      )}

      {(st.skipped ?? []).length > 0 && (
        <Section id="up-skipped">
          <SectionHead title={t("不在清单里的账户", "Accounts outside the list")} />
          <SectionBody>
            {st.skipped.map((s) => (
              <div
                key={`${s.id}-${s.name}`}
                className="flex min-h-14 flex-col justify-center px-1 py-2"
              >
                <span className="text-sm font-bold text-ink">{s.name}</span>
                <span className="text-min text-ink-3">{s.reason}</span>
              </div>
            ))}
          </SectionBody>
        </Section>
      )}

      {unknown.length > 0 && (
        <Section id="up-unknown">
          <SectionHead title={t("无法识别的文件", "Unrecognized files")} />
          <SectionBody>
            {unknown.map((u) => (
              <UnknownFileRow key={u.name} month={month} u={u} onChanged={touched} />
            ))}
          </SectionBody>
        </Section>
      )}

      {identShown && (
        <Section id="up-identify">
          <SectionHead
            title={t("识别", "Process")}
            meta={
              blocked && !nextShown
                ? blockedWords
                : ident?.ran && !blocked
                  ? t('每份账单都能读取', 'All statements are readable')
                  : t('确认每份账单都能被读取', 'Check whether each statement is readable')
            }
          />
          <SectionBody>
            {
}
            {!hosted && (
              <Button loading={identBusy} onClick={runIdentify}>
                {ident || recheck ? t("重新识别", "Process again") : t("识别", "Process")}
              </Button>
            )}
            {recheck && !ident && !nextShown && (
              <p className={`${hosted ? 'mt-0' : 'mt-3'} mb-0 text-sm text-warn`}>
                {hosted
                  ? identify?.rerun
                    ? t('点上方「' + identify.rerun + '」再继续。', 'Select ' + identify.rerun + ' above before continuing.')
                    : t("重新识别后才能继续。", "Reprocess before continuing.")
                  : t("文件有变动，重新识别后才能继续。", "Files changed. Reprocess before continuing.")}
              </p>
            )}
            {hosted && ident?.blocking && (
              <p className="mt-0 mb-0 text-sm text-neg">
                {badFiles.length > 0 ? t('先处理标红的账单' + rerunAt + '。', 'Resolve the flagged statements before continuing.') : blockedGuide}
              </p>
            )}
            {ident && !ident.ran && (
              <p className={`${hosted ? 'mt-0' : 'mt-3'} mb-0 text-sm text-ink-3`}>
                {ident.detail}
              </p>
            )}
            {ident && ident.ran && billFiles.length > 0 && (
              <div className={`${hosted && !ident.blocking ? 'mt-0' : 'mt-3'} flex flex-col gap-2`}>
                {billFiles.map((f) => (
                  <IdentifyRow
                    key={f.name}
                    month={month}
                    f={f}
                    sourceAccountId={fileOwnerId(st.channels, f.name)}
                    canReupload={canReupload(f)}
                    onReupload={() => pickers.current.get(f.name)?.()}
                    hideDetail={reportDetailSaid(f)}
                    onChanged={touched}
                  />
                ))}
              </div>
            )}
            {
}
            {ident && (enrichHeads.length > 0 || shotFiles.length > 0) && (
              <div data-identify-enrich className="mt-6 flex flex-col gap-2">
                <p className="m-0 text-sm font-bold text-ink">{t("辅助单据", "Supporting documents")}</p>
                {enrichHeads.map(([id, s]) => {
                  const row = st.enrichment.find(item => item.id === id)
                  const name = row ? uploadName(row, t) : chanNames.get(id) ?? t("辅助资料", "Supporting document")
                  return <EnrichHead key={id} source={id} name={name} s={s} />
                })}
                {shotFiles.map((f) => (
                  <IdentifyRow
                    key={f.name}
                    month={month}
                    f={f}
                    canReupload={canReupload(f)}
                    onReupload={() => pickers.current.get(f.name)?.()}
                    hideDetail={
                      reportDetailSaid(f) || (ocrSaid && f.reason.code === 'ocr_unavailable')
                    }
                    onChanged={touched}
                  />
                ))}
              </div>
            )}
          </SectionBody>
        </Section>
      )}

      {scoped && st.can_check_funding && <div className="flex flex-wrap items-center gap-3">
        <Button variant="outline" size="sm" loading={identBusy} disabled={sourceControls?.locked}
          onClick={runIdentify}>{err ? t('重试核对','Retry') : t('核对付款账户', 'Check funding accounts')}</Button>
        {err && <Banner tone="bad">{err}</Banner>}
        {ident && !identBusy && !ident.blocking && !ident.payment_reconciliation?.issues.length &&
          <span role="status" className="text-sm text-ink-3">{t('暂无待确认的付款', 'No payments to confirm')}</span>}
        {ident?.blocking && !ident.payment_reconciliation?.issues.length &&
          <span role="alert" className="text-sm text-neg">{t('请检查账单后重试。', 'Check the statements and try again.')}</span>}
      </div>}
      <PaymentReconciliationIssues
        key={month}
        onConfirmed={() => { touched(true); runIdentify() }}
        report={ident?.payment_reconciliation}
        month={month}
        hostedRerun={hosted ? identify?.rerun : undefined}
      />

      {st.api.length > 0 && <Section id="up-api">
        <SectionHead title={t("在线取数", "Connected sources")} />
        <SectionBody>
          {st.api.map((c) => (
            <div key={chanKey(c)} data-source-upload-owner>
              <div className={ROW}>
                <span aria-hidden="true" className="shrink-0">
                  <ChannelLogo id={c.id} label={c.name} size={30} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-body font-bold text-ink [overflow-wrap:anywhere]">{c.name}</span>
                  {!scoped && c.source && <span className="block text-min text-ink-3 [overflow-wrap:anywhere]">{uploadGuide(c, t)}</span>}
                </span>
              </div>
              {rowStatus(`api:${chanKey(c)}`)}
            </div>
          ))}
        </SectionBody>
      </Section>}

      {unmatchedSources.length > 0 && sourceControls && (
        <Section id="up-other-sources">
          <SectionHead title={t("其他来源", "Other sources")} />
          <SectionBody>
            {unmatchedSources.map((source) => (
              <div key={source.id} data-source-upload-owner>
                <div className={ROW}>
                  <ChannelLogo id={source.channel_id} size={30} />
                  <span className="min-w-0 break-words text-sm font-bold">{source.label}</span>
                </div>
                {sourceStatus(source)}
              </div>
            ))}
          </SectionBody>
        </Section>
      )}

      {!embedded && (
        <Section id="up-next">
          {closed ? (
            <>
              <SectionHead title={t("本月已结账", "This month is closed")} />
              <SectionBody>
                <p className="mt-0 mb-3.5 text-sm text-ink-3">
                  {t("回看当时资料；此时上传需重新入账才进报表。", "New uploads appear in reports only after reposting.")}
                </p>
                <Button onClick={() => navigate(`${BASE}/statements`)}>{t("查看本月报表", "View monthly reports")}</Button>
              </SectionBody>
            </>
          ) : (
            <>
              <SectionHead
                title={t("下一步", "Next")}
                meta={
                  blocked
                    ? blockedWords
                    : st.complete
                      ? t('账户已收齐', 'All required statements received')
                      : t('还差 ' + st.missing.length + ' 个：' + st.missing.map(m => m.label).join('、'), 'Missing statements: ' + st.missing.map(m => m.label).join(', '))
                }
              />
              <SectionBody>
                <p className={`mt-0 mb-3.5 text-sm ${blocked ? 'text-neg' : 'text-ink-3'}`}>
                  {blocked
                    ? ident
                      ? blockedGuide
                      : t("重新识别后才能继续。", "Reprocess before continuing.")
                    : st.complete
                      ? t("账单已到齐。", "All statements received.")
                      : t("缺的账单可稍后补。", "You can add missing statements later.")}
                </p>
                <div className="flex flex-wrap items-center gap-3">
                  <Button disabled={blocked} onClick={() => navigate(`${BASE}/month/${month}`)}>
                    {t("回到流程页", "Back to month-end close")}
                  </Button>
                </div>
              </SectionBody>
            </>
          )}
        </Section>
      )}
    </div>
  )
}
