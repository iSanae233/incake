import { useState } from 'react'
import { useI18n } from '../i18n'
import { useViewState } from '../api/useRead'
import { CollapseChevron } from './Collapse'
import { ChoiceGroup } from './ChoiceGroup'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

 
export const REPORT_ITEM_WIDTH = 'w-[clamp(9rem,40cqw,20rem)]'

 
export function reportHierarchy<T extends { id: string; parent_id: string | null }>(rows: T[]) {
  const byId = new Map(rows.map(row => [row.id, row]))
  const parents = new Set(rows.flatMap(row => row.parent_id ? [row.parent_id] : []))
  const ancestors = (row: T) => {
    const chain: string[] = [], seen = new Set([row.id])
    let parent = row.parent_id
    while (parent && byId.has(parent) && !seen.has(parent)) {
      seen.add(parent); chain.unshift(parent); parent = byId.get(parent)!.parent_id
    }
    return chain
  }
  return { parents, ancestors }
}

 
export function useReportOutline(initialLevel = 2, persistenceKey?: string, depths: number[] = []) {
  const { t } = useI18n()
  const [localLevel, setLocalLevel] = useState(initialLevel)
  const [localNodes, setLocalNodes] = useState<Record<string, boolean>>({})
  const [saved, setSaved] = useViewState(persistenceKey ?? 'report-outline.unused', { level: initialLevel, nodes: {} as Record<string, boolean> })
   
   
  const levels = [...new Set(depths)].sort((a, b) => a - b)
  const selectedLevel = persistenceKey ? saved.level : localLevel
  const level = levels.find(value => value >= selectedLevel) ?? levels.at(-1) ?? 0
  const nodes = persistenceKey ? saved.nodes : localNodes
  const setLevel = (value: number) => persistenceKey ? setSaved(old => ({ ...old, level: value })) : setLocalLevel(value)
  const setNodes = (next: Record<string, boolean> | ((old: Record<string, boolean>) => Record<string, boolean>)) => {
    if (persistenceKey) setSaved(old => ({ ...old, nodes: typeof next === 'function' ? next(old.nodes) : next }))
    else setLocalNodes(next)
  }
  const open = (key: string, depth: number) => nodes[key] ?? level > depth
  const reveal = (keys: string[]) => setNodes(old => ({ ...old, ...Object.fromEntries(keys.map(key => [key, true])) }))
  const label = (key: string, text: string, depth: number, hasChildren: boolean, indent = true) => !hasChildren
    ? <span title={text} className={`inline-block max-w-full whitespace-normal [overflow-wrap:anywhere] ${depth > 0 && indent ? 'ml-4' : ''}`}>{text}</span> : (
    <button type="button" aria-expanded={open(key, depth)} data-report-node={key} title={text}
      onClick={() => setNodes((old) => ({ ...old, [key]: !open(key, depth) }))}
      className={`inline-flex min-w-0 max-w-full items-start gap-1 rounded-input whitespace-normal text-left cursor-pointer focus-visible:ring-3 focus-visible:ring-bright focus-visible:outline-none ${depth > 0 && indent ? 'ml-4' : ''}`}>
      <CollapseChevron open={open(key, depth)} className="mt-0.5 size-3.5 shrink-0" /><span className="min-w-0 [overflow-wrap:anywhere]">{text}</span>
    </button>
  )
  const options = levels.map((depth, index)=>({value:String(depth),label: index === 0 ? t('汇总', 'Summary') : index === levels.length - 1 ? t('明细', 'Details') : levels.length === 3 ? t('分组', 'Grouped') : t(`第${index + 1}层`, `Level ${index + 1}`)}))
  const change = (value: string) => { setLevel(Number(value)); setNodes({}) }
  const value = Object.keys(nodes).length ? null : String(level)
  const controls = levels.length < 2 ? null : levels.length <= 3
    ? <ChoiceGroup label={t('报表展开层级', 'Report detail level')} value={value} options={options} onChange={change}/>
    : <Select value={value} items={options} onValueChange={next => { if (typeof next === 'string') change(next) }}>
      <SelectTrigger className="w-36" aria-label={t('报表展开层级', 'Report detail level')}><SelectValue placeholder={t('自定义', 'Custom')}/></SelectTrigger>
      <SelectContent>{options.map(option => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
    </Select>
  return { open, reveal, label, controls }
}
