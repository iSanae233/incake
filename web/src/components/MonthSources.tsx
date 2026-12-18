import { useI18n } from "../i18n"
import type { ExtractionSource, SourceDirectory } from '../api/sourceTypes'
import { StatementSummaryView } from './StatementSummaryView'
import { N26StatementTotals } from './N26StatementTotals'
import { Button } from './ui/button'
import type { UploadRecovery } from './upload/uploadModel'

export interface MonthSourceControls {
  locked: boolean
  onSelect: (id: string) => void
  onCredentials: (channel: string) => void
}

export function recognitionStatus(source: ExtractionSource) {
  return source.last_attempt?.outcome === 'failed' ? 'failed' : source.status
}

export function MonthSourceStatus({
  source,
  directory,
  controls,
  uploadRecovery,
  currentSummaryShown = false
}: {
  source: ExtractionSource
  directory: SourceDirectory
  controls: MonthSourceControls
  uploadRecovery?: UploadRecovery
  currentSummaryShown?: boolean
}) {
  const { t: uiText } = useI18n()
  const recognition = recognitionStatus(source)
  const failed = recognition === 'failed'
  const online = source.kind === 'online' && !source.files.length
  const status = failed
    ? source.last_success?.published ? uiText('识别失败，保留旧结果', 'Processing failed. Previous results kept.') : uiText('识别失败', 'Processing failed')
    : recognition === 'missing'
      ? online
        ? source.recovery_action === 'check_credentials' ? uiText('待连接', 'Connection needed') : uiText('待取数', 'Ready to fetch')
        : source.required_for_close
          ? uiText('待上传', 'Upload needed')
          : uiText('选传', 'Optional')
      : recognition === 'ready'
        ? online
          ? uiText('待取数', 'Ready to fetch')
          : uiText('待识别', 'Ready to process')
        : recognition === 'stale'
          ? uiText('待更新', 'Update needed')
          : uiText('当前结果可用', 'Current results available')
  const coverage = directory.completeness.advisories?.find(
    notice => notice.source_id === source.id && notice.code === 'source_coverage_unverified'
  )
  const n26 = source.last_success?.n26_statement_summary
  const statement = source.last_success?.statement_summary
  const historical = source.last_success?.historical_declaration
  const supplementalEmpty = source.kind === 'supplement' && source.status === 'missing' && !failed
  const statusCovered = supplementalEmpty || (online && !!source.disabled_reason && !failed && recognition !== 'stale') || source.kind === 'file' && !failed && (
    (source.status === 'missing' && source.required_for_close) ||
    (source.selectable && (source.status === 'ready' || source.status === 'current'))
  )
  return (
    <div
      data-current-source={source.id}
      tabIndex={-1}
      className={`ml-10 min-w-0 rounded-input text-min focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright ${supplementalEmpty ? '' : 'pb-3'}`}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
      {!statusCovered &&
        <span className={failed || source.status === 'stale' ? 'text-warn' : 'text-ink-3'}>{status}</span>}
      {source.disabled_reason && (
        <span className="min-w-0 break-words text-ink-3">{source.disabled_reason}</span>
      )}
      {source.last_attempt?.outcome === 'failed' &&
        source.last_attempt.detail !== source.disabled_reason && (
          <span className="min-w-0 break-words text-warn">
            {source.last_attempt.detail || uiText("上次识别未完成", "Previous import incomplete")}
          </span>
        )}
      {source.selectable && (
        <Button
          size="sm"
          variant="outline"
          disabled={controls.locked}
          onClick={() => controls.onSelect(source.id)}
        >
          {source.status === 'current'
            ? uiText("重新识别此来源", "Reprocess this source")
            : online
              ? uiText("选择取数", "Select data to fetch")
              : uiText("选择识别", "Select files to process")}
        </Button>
      )}
      {source.recovery_action === 'check_credentials' && (
        <Button
          size="sm"
          variant="outline"
          data-source-credentials
          onClick={() => controls.onCredentials(source.channel_id)}
        >
          {uiText("检查连接设置", "Check connection settings")}
        </Button>
      )}
      {uploadRecovery && (
        <Button size="sm" variant="outline" data-source-upload-recovery
          disabled={controls.locked} onClick={uploadRecovery.focus}>
          {uploadRecovery.label}
        </Button>
      )}
      </div>
      {statement && !(currentSummaryShown && recognition === 'current') && <div className="mt-2 space-y-1 group-has-[[data-statement-comparison]]/statement-owner:hidden" data-source-statement>
        {recognition !== 'current' && <div className="text-ink-3">{uiText('上次已采用的结单', 'Last statement used')}</div>}
        <StatementSummaryView statement={statement} />
      </div>}
      {n26 && <div className="mt-2 space-y-1" data-n26-source-summary>
        <p className="m-0 flex flex-wrap gap-x-3 text-ink-3">
          <span>{failed || source.status === 'stale' ? uiText("上次已采用的结单", "Last statement used") : uiText("结单期间", "Statement period")} {n26.opening_date} {uiText("至", "to")} {n26.closing_date}</span>
          <span>{uiText("IBAN 尾号", "IBAN ending in")} {n26.iban_tail}</span>
        </p>
        <N26StatementTotals statement={n26} />
      </div>}
      {(coverage || historical?.from && historical.to) && <details className="mt-1 text-ink-3">
        <summary className="min-h-8 w-fit cursor-pointer content-center">{uiText("资料采用依据", "Source details")}</summary>
        {coverage && <p className="m-0 [overflow-wrap:anywhere]">{coverage.detail}</p>}
        {historical?.from && historical.to &&
          <p className="m-0 [overflow-wrap:anywhere]">{uiText("历史人工期间记录", "Previous manual period records")} {historical.from} {uiText("至", "to")} {historical.to}</p>}
      </details>}
    </div>
  )
}
