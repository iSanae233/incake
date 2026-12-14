import { useState } from 'react'
import { ChevronDown, Plus } from 'lucide-react'
import { Combobox as ComboboxPrimitive } from '@base-ui/react/combobox'
import { InputGroupAddon, InputGroupButton } from '../ui/input-group'
import type { CatalogChannel } from '../../api/types'
import { useI18n } from '../../i18n'
import type { ManagedInstitution } from '../../api/accountRegistration'
import { StatementFormats } from './StatementFormats'
import { Button } from '../ui/button'
import { Combobox, ComboboxInput, ComboboxContent, ComboboxList, ComboboxCollection,
  ComboboxEmpty, ComboboxItem, ComboboxGroup, ComboboxLabel } from '../ui/combobox'

export type Institution = { key: string; channel: CatalogChannel; slot?: string; name: string; have: number }

export function availableInstitutions(catalog: CatalogChannel[], accounts: { channel: string; slot?: string }[]) {
  const choices: Institution[] = []
  for (const channel of catalog) {
    if (channel.role === 'enrichment') continue
    const used = accounts.filter(row => row.channel === channel.id)
    if (channel.instance_mode !== 'multiple' && channel.slots?.length) {
      for (const slot of channel.slots) {
        if (!used.some(row => row.slot === slot.key)) choices.push({
          key: channel.id + ':' + slot.key, channel, slot: slot.key,
          name: channel.name + '（' + slot.name + '）', have: 0,
        })
      }
    } else if (!used.length || channel.instance_mode === 'multiple' || channel.instance_mode === 'tail') {
      choices.push({ key: channel.id, channel, name: channel.name, have: used.length })
    }
  }
  return choices
}

function searchable(value: string) {
  return value.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
}

export function InstitutionPicker({ choices, selected, disabled, onSelect, onOther, institutions, onFormat }: {
  institutions?: ManagedInstitution[]
  onFormat?: (format: ManagedInstitution) => void
  choices: Institution[]
  selected?: Institution
  disabled: boolean
  onSelect: (choice?: Institution) => void
  onOther?: (name: string) => void
}) {
  const { t } = useI18n()
  const [typed, setTyped] = useState('')
  const regions: Record<string, string> = {
    '国内': 'Mainland China', '香港': 'Hong Kong', '境外': 'International', '欧洲': 'Europe',
    '多币种': 'Multi-currency', '投资': 'Investments', '加密资产': 'Crypto',
  }
  const groups = new Map<string, string[]>()
  const labels = new Map<string, string>()
  const byKey = new Map(choices.map(choice => [choice.key, choice]))
  for (const { key, name, channel, slot } of choices) {
    const suffix = slot === 'main' ? 'Main' : slot === 'alt' ? 'Secondary' : channel.slots?.find(item => item.key === slot)?.name
    labels.set(key, t(name, (channel.name_en || channel.name) + (suffix ? ' (' + suffix + ')' : '')))
    const region = t(channel.region, regions[channel.region] ?? channel.region)
    if (!groups.has(region)) groups.set(region, [])
    groups.get(region)!.push(key)
  }
  const formats = new Map<string, ManagedInstitution>()
  const community = t('已安装的账单格式', 'Installed formats')
  for (const format of onFormat ? institutions ?? [] : []) {
    const key = 'format:' + format.provider
    formats.set(key, format)
    labels.set(key, [t(format.name, format.name_en), t(format.export_name, format.export_name_en)].join(' '))
    if (!groups.has(community)) groups.set(community, [])
    groups.get(community)!.push(key)
  }
  const searchLabel = t('银行或机构', 'Bank or institution')
  return <div className="grid min-w-0 gap-2">
    {(choices.length > 0 || formats.size > 0) && <div className="grid min-w-0 gap-1.5">
      <span className="text-min text-ink-3">{searchLabel}</span>
      <Combobox items={Array.from(groups, ([label, items]) => ({ label, items }))}
        value={selected?.key ?? null} disabled={disabled}
        itemToStringLabel={(key: string) => labels.get(key) ?? ''}
        filter={(key: string, query: string) => {
          const format = formats.get(key)
          if (format) return [format.name, format.name_en, format.region, format.export_name, format.export_name_en,
            ...format.aliases].some(label => searchable(label).includes(searchable(query)))
          const item = byKey.get(key)
          if (!item) return false
          const { channel, name } = item
          return [name, channel.name_en, channel.id, channel.region].some(part =>
            part && searchable(part).includes(searchable(query)))
        }}
        onInputValueChange={(query, details) => {
          if (details.reason === 'input-change' || details.reason === 'clear-press') {
            setTyped(query)
            if (selected) onSelect()
          }
        }}
        onValueChange={key => {
          if (typeof key === 'string') {
            setTyped('')
            const format = formats.get(key)
            if (format) onFormat?.(format)
            else {
              const option = byKey.get(key)
              onSelect(option && { ...option, name: labels.get(key) || option.name })
            }
          }
        }}>
        <ComboboxInput className="w-full" showTrigger={false} aria-label={searchLabel} autoComplete="off" disabled={disabled}
          placeholder={t('搜索银行或机构', 'Search banks or institutions')}
          onKeyDownCapture={event => {
            if (event.key === 'Enter' && !event.currentTarget.getAttribute('aria-activedescendant')) event.preventDefault()
          }}>
          <InputGroupAddon align="inline-end">
            <InputGroupButton type="button" disabled={disabled} size="icon-xs"
              render={<ComboboxPrimitive.Trigger data-slot="select-trigger" aria-label={t('展开机构列表', 'Show institutions')}/>}>
              <ChevronDown aria-hidden="true"/>
            </InputGroupButton>
          </InputGroupAddon>
        </ComboboxInput>
        <ComboboxContent>
          <ComboboxEmpty>{onOther && typed.trim()
            ? <Button type="button" variant="link" className="max-w-full h-auto px-2 py-1 whitespace-normal"
                onClick={() => onOther(typed.trim())}>{t('添加其他银行或机构', 'Add another bank or institution')}</Button>
            : t('没有匹配的机构', 'No matching institution')}</ComboboxEmpty>
          <ComboboxList>
            <ComboboxCollection>{(group: { label: string; items: string[] }) =>
              <ComboboxGroup key={group.label} items={group.items}>
                <ComboboxLabel>{group.label}</ComboboxLabel>
                <ComboboxCollection>{(key: string) => {
                  const have = byKey.get(key)?.have
                  return <ComboboxItem key={key} value={key}>
                    <span className="min-w-0 wrap-anywhere">{labels.get(key)}
                      {!!have && <span className="text-min text-ink-3">{t('（已有 ' + have + ' 个，可再添）', ' (' + have + ' added)')}</span>}
                    </span>
                  </ComboboxItem>
                }}</ComboboxCollection>
              </ComboboxGroup>}
            </ComboboxCollection>
          </ComboboxList>
        </ComboboxContent>
      </Combobox>
    </div>}
    {onFormat && !selected && <div className="flex flex-wrap items-center gap-2">
      <StatementFormats mode="picker" query={typed.trim()} onSelect={onFormat} disabled={disabled}/>
    </div>}
    {onOther && <Button type="button" variant="link" disabled={disabled}
      className="h-auto max-w-full justify-self-start px-0 py-1 text-left whitespace-normal"
      onClick={() => onOther(typed.trim())}>
      <Plus aria-hidden="true"/>{t('添加其他银行或机构', 'Add another bank or institution')}
    </Button>}
    {!choices.length && !onOther && <p className="m-0 text-sm text-ink-3">
      {t('暂无其他可添加的机构。', 'No more institutions are available.')}
    </p>}
  </div>
}
