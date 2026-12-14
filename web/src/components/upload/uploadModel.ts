import {BASE} from '../../router'
import type {UploadChannelRow,IdentifyFile,IdentifyResult,UploadMonthState} from '../../api/types'
import type { Locale } from '../../i18n'
import type {SourceDirectory} from '../../api/sourceTypes'
export const ROW = 'flex min-h-14 min-w-0 items-center gap-3 rounded-input px-1 py-1'

export const UNDER = 'ml-10 py-1.5'

export type UploadRecovery = { label: string; focus: () => void }
export type UploadRecoveries = ReadonlyMap<string, UploadRecovery>

export const fileFormats = (ext: string[]) => ext.map(e => e.replace(/^\./, '').toUpperCase()).join(' / ')
export const acceptsFile = (name: string, ext: string[]) =>
  ext.some(e => name.toLowerCase().endsWith('.' + e.replace(/^\./, '').toLowerCase()))

 
export function bytes(n: number, locale: Locale): string {
  return `${n.toLocaleString(locale)} ${locale === 'en' ? 'bytes' : '字节'}`
}

 
export const when = (mtime: number, locale: Locale) => new Date(mtime * 1000).toLocaleString(locale)

 
export const chanKey = (c: UploadChannelRow) => c.community_csv
  ? JSON.stringify([c.id, c.slot, c.account_id, c.format_id])
  : c.account_id || `${c.id}|${c.slot ?? ''}`
export const fileOwnerId = (channels: UploadChannelRow[], name: string) => {
  const matches = channels.filter(channel => channel.file?.name === name)
  return matches.length === 1 ? matches[0]!.account_id ?? undefined : undefined
}




const readable = (f: IdentifyFile) => f.reason.code === 'ok'
export const unreadable = (f: IdentifyFile) => !readable(f)



export const isBill = (f: IdentifyFile) => f.role !== 'enrichment'

 
export type HostedIdentify = {
   
  result: IdentifyResult | null
   
  recheck: boolean
   
  rerun?: string
}



export const setupFieldHref = (channel?: string) =>
  `${BASE}/setup#${channel ? `field-${channel}` : 'setup-fields'}`



export type Pickers = Map<string, () => void>


export function uploadSourceOwners(uploads: UploadMonthState, directory?: SourceDirectory | null) {
  const sourceOwners = new Map<string, string>()
  for (const source of directory?.sources ?? []) {
    const candidates = source.kind === 'online' ? uploads.api : uploads.channels
    const sameChannel = candidates.filter((row) => row.id === source.channel_id)
    const exact = sameChannel.filter((row) =>
      source.account_id ? row.account_id === source.account_id : !row.account_id
    )
    const matches = exact.length
      ? exact
      : sameChannel.length === 1 && !sameChannel[0]!.account_id
        ? sameChannel
        : []
    if (matches.length === 1)
      sourceOwners.set(
        source.id,
        `${source.kind === 'online' ? 'api' : 'file'}:${chanKey(matches[0]!)}`
      )
    else if (source.kind !== 'online' && uploads.enrichment.some((row) => row.id === source.channel_id))
      sourceOwners.set(source.id, `enrich:${source.channel_id}`)
  }
  return sourceOwners
}
