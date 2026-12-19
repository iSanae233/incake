import { useI18n } from "../i18n"
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from './ui/popover'
import { Button } from './ui/button'

export function JournalText({ label, preview, previewContent, children, unavailable = false, copyText }: {
  label: string
  preview: string
  previewContent?: ReactNode
  children?: ReactNode
  unavailable?: boolean
  copyText?: string
}) {
  const { t: uiText } = useI18n()
  const text = useRef<HTMLSpanElement>(null)
  const [clipped, setClipped] = useState(false)
  const [copyStatus, setCopyStatus] = useState('')
  useLayoutEffect(() => {
    const node = text.current
    if (!node) return
    const update = () => setClipped(node.scrollHeight > node.clientHeight + 1 || node.scrollWidth > node.clientWidth + 1)
    const observer = new ResizeObserver(update)
    observer.observe(node); update()
    return () => observer.disconnect()
  }, [preview])
  const content = <span ref={text} data-journal-text-preview className="line-clamp-2 whitespace-pre-wrap [overflow-wrap:anywhere]">
    {preview === '' ? '—' : previewContent ?? preview}
  </span>
  const expanded = clipped || unavailable
  return <Popover onOpenChange={open => { if (open) setCopyStatus('') }}>
    {copyText !== undefined ? <>
      {content}
      {expanded && <PopoverTrigger aria-label={label + uiText('：查看全文', ': Show full text')}
        className="rounded-input text-min text-forest underline underline-offset-2 outline-none focus-visible:ring-3 focus-visible:ring-bright">
        {uiText("查看全文", "Show full text")}
      </PopoverTrigger>}
    </> : <PopoverTrigger disabled={!expanded} aria-label={label + uiText('：查看全文', ': Show full text')}
      className="block w-full rounded-input text-left text-table text-ink outline-none disabled:cursor-text focus-visible:ring-3 focus-visible:ring-bright">
      {content}
    </PopoverTrigger>}
    <PopoverContent align="start" className="w-[min(36rem,calc(100vw-2rem))] whitespace-normal [overflow-wrap:anywhere]">
      <PopoverTitle>{label}</PopoverTitle>
      <div className="mt-2 space-y-2 whitespace-pre-wrap select-text">{children ?? (preview || '—')}</div>
      {unavailable && <p className="mb-0 mt-2 text-min text-ink-3">{uiText("此版本缺少完整对方或摘要。", "Incomplete payee or description in this version.")}</p>}
      {copyText && <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" onClick={async () => {
          try {
            await navigator.clipboard.writeText(copyText)
            setCopyStatus(uiText('已复制', 'Copied'))
          } catch {
            setCopyStatus(uiText('无法自动复制，可选择上方文字', 'Could not copy. Select the text above.'))
          }
        }}>{uiText("复制文字", "Copy text")}</Button>
        <span role="status" className="text-min text-ink-3">{copyStatus}</span>
      </div>}
    </PopoverContent>
  </Popover>
}
