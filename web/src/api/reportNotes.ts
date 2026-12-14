import type { NoteItem, NoteSection, ReportNotes } from './types'

type NotesRead = { status: 'absent' } | { status: 'invalid' } | { status: 'ready'; notes: ReportNotes }

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(item => typeof item === 'string')
}

export function reportNoteItem(value: unknown): value is NoteItem {
  return record(value) && (value.id === undefined || typeof value.id === 'string') &&
    typeof value.heading === 'string' && strings(value.paragraphs) &&
    (value.fields === undefined || record(value.fields))
}

function noteSection(value: unknown): value is NoteSection {
  return record(value) && typeof value.key === 'string' && typeof value.no === 'string' &&
    typeof value.title === 'string' && typeof value.standard === 'string' &&
    typeof value.empty === 'boolean' && (value.empty ? typeof value.note === 'string' : value.note === null) &&
    Array.isArray(value.items) && value.items.every(reportNoteItem)
}



export function readReportNotes(value: unknown, month: string): NotesRead {
  if (value == null) return { status: 'absent' }
  if (!record(value) || typeof value.version !== 'number' || !Number.isInteger(value.version) ||
    value.version < 1 || value.month !== month || !Array.isArray(value.sections) ||
    !value.sections.every(noteSection)) return { status: 'invalid' }
  return { status: 'ready', notes: value as unknown as ReportNotes }
}



export function noteSectionsForReading(notes: ReportNotes, english = false): NoteSection[] {
  if (english || (notes.version !== 2 && notes.version !== 3)) return notes.sections
  const impacts = new Map<string, Set<string>>()
  return notes.sections.map(section => ({
    ...section,
    items: section.items.map(item => {
      const { id, fields } = item
      if (!id || fields?.effect_scope !== 'decision' || !strings(fields.effect_lines)) return item
      const impact = fields.effect_lines.length > 0
        ? `整项决议的影响（确认时）：${fields.effect_lines.join('；')}。`
        : '本次变更无可量化的金额影响。'
      if (!item.paragraphs.includes(impact)) return item
      const emitted = impacts.get(id) ?? new Set<string>()
      if (emitted.has(impact)) return { ...item, paragraphs: item.paragraphs.filter(p => p !== impact) }
      emitted.add(impact)
      impacts.set(id, emitted)
      return item
    }),
  }))
}
