import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ChartNoAxesCombined, ChevronRight, CreditCard, Landmark, LayoutGrid, Plus, Search, Wallet } from 'lucide-react'
import { type Translate, useI18n } from '../../i18n'
import { requestJson } from '../../api/transport'
import { directoryPath } from '../../api/statementFormats'
import type { ManagedInstitution, ManagedProduct } from '../../api/accountRegistration'
import type { Institution } from './InstitutionPicker'
import { bankNames } from './bankNames'
import { type Trial, canImport } from './TrialLayout'
import { ChannelLogo } from '../ChannelIcon'
import { Input } from '../ui/input'
import { Button } from '../ui/button'

export type LocalDirectory = {
  digest: string
  ready: boolean
  formats: Trial[]
  sources: Record<string,{repository:string; commit:string; license:string; notice:string; changes:string}>
}
export function useLocalDirectory(enabled: boolean) {
  const [catalog,setCatalog] = useState<LocalDirectory>()
  const [failed,setFailed] = useState(false)
  const [attempt,setAttempt] = useState(0)
  useEffect(() => {
    if (!enabled) { setCatalog(undefined); setFailed(false); return }
    const controller = new AbortController()
    requestJson<LocalDirectory>(directoryPath+'/trials',{signal:controller.signal}).then(result => {
      if (controller.signal.aborted) return
      if (!result?.digest || !Array.isArray(result.formats) || typeof result.ready !== 'boolean') throw Error()
      setCatalog({...result,formats:result.formats.filter(canImport)})
    }).catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  },[enabled,attempt])
  return {catalog,failed,retry:()=>{setFailed(false);setAttempt(n=>n+1)}}
}

const norm = (s:string) => s.normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]/gu,'')
export function bankTitle(f:Trial,t:Translate) {
  const raw = f.name.replace(/ · default$/,'').replaceAll(' · ',' ')
  const info = bankNames[f.format_id]
  if (!info) return {name:raw,detail:'',aliases:[f.name,f.locator],product:'' as const}
  const [bank,region,kind,aliases] = info
  const product: ManagedProduct | '' = /credit card/i.test(raw) ? 'credit_card'
    : /savings|checking|current account/i.test(raw) ? 'deposit' : ''
  const code = raw.match(/^([A-Z]{2}) /)?.[1]
  const place = code ? new Intl.DisplayNames('en',{type:'region'}).of(code==='UK'?'GB':code) : ''
  const english = raw.replace(/^[A-Z]{2} /,'')
  const detail = [region,kind].filter(Boolean).join(' ')
  return {name:t(bank,english),detail:t(detail,place??''),product,
    aliases:[raw,f.locator,bank,detail,region+bank+kind,bank+region+kind,...aliases,...aliases.map(a=>a+kind)]}
}

const categories = {
  all: { label: ['全部', 'All'], icon: LayoutGrid },
  wallet: { label: ['支付钱包', 'Payment wallets'], icon: Wallet },
  bank: { label: ['银行与机构', 'Banks and institutions'], icon: Landmark },
  card: { label: ['信用卡', 'Credit cards'], icon: CreditCard },
  investment: { label: ['投资与加密', 'Investments and crypto'], icon: ChartNoAxesCombined },
} as const
type Category = keyof typeof categories
type InstitutionCategory = Exclude<Category, 'all'>

// Display classification for known formats whose names do not specify the account type.
const formatCategories = new Map<string, InstitutionCategory>([
  ['trial-firefly-425277d6f1ea', 'card'], // DKB legacy credit card
  ['trial-firefly-db0d3329633d', 'card'], // Barclaycard
  ['trial-firefly-1219e6f922d5', 'card'], // American Express Canada
  ['trial-bank2ynab-d628b06e74e1', 'card'], // American Express Netherlands
  ['trial-bank2ynab-521e445366cd', 'card'], // KBC credit
  ['trial-bank2ynab-0d4ffe9aed1a', 'card'], // Swisscard
  ['trial-bank2ynab-9b886fa32a1d', 'card'], // Amazon Visa LBB
  ['trial-bank2ynab-17fd88b017bc', 'card'], // John Lewis Partnership Card
  ['trial-bank2ynab-084759e6aaef', 'card'], // John Lewis Partnership Card (legacy)
  ['trial-bank2ynab-e584a170d0c4', 'investment'], // Crypto.com
  ['trial-firefly-70e8894427f4', 'investment'], // Questrade
  ['trial-firefly-a7c36c33e94c', 'investment'], // flatex
  ['trial-firefly-196bc45026f6', 'wallet'], // Payoneer
  ['trial-bank2ynab-0aec3eab7799', 'wallet'], // Neteller
])

export type BankPosition = { query:string; category?:Category; id?:string; offset?:number }
export function AccountBanks({native,installed,catalog,position,choose,chooseLocal,chooseInstalled,manual}:{
  native:Institution[]; installed:ManagedInstitution[]; catalog:LocalDirectory; position:BankPosition
  choose:(item:Institution)=>void; chooseLocal:(item:Trial)=>void
  chooseInstalled:(item:ManagedInstitution)=>void; manual:(name:string)=>void
}) {
  const {t}=useI18n()
  const [query,setQuery]=useState(position.query)
  const [category,setCategory]=useState<Category>(position.category??'all')
  const box=useRef<HTMLUListElement>(null)
  const input=useRef<HTMLInputElement>(null)
  useLayoutEffect(()=>{
    const row=Array.from(box.current?.querySelectorAll('button')??[]).find(e=>e.dataset.bank===position.id)
    if(row&&box.current){box.current.scrollTop=position.offset??0;row.focus({preventScroll:true})}
    else input.current?.focus({preventScroll:true})
  },[position])
  const words=query.trim().split(/[\s,，]+/).map(norm)
  const institutions=[
    ...native.map(item=>{
      const c=item.channel
      const suffix=item.slot?c.slots?.find(s=>s.key===item.slot)?.name:''
      const name=t(item.name,(c.name_en||c.name)+(suffix?' ('+suffix+')':''))
      const category: InstitutionCategory = c.group_en === 'Daily spending' ? 'wallet'
        : c.group_en === 'Investments and crypto' ? 'investment' : 'bank'
      return {name,id:'native-'+item.key,aliases:[item.name,c.name_en||'',c.id,c.region],logo:c.id,category,
        detail:item.have?t('已有 '+item.have+' 个',item.have+' added'):'',open:()=>choose(item)}
    }),
    ...installed.map(item=>{
      const category: InstitutionCategory = item.product==='credit_card'?'card':'bank'
      return {name:t(item.name,item.name_en),id:'ext-'+item.provider,
        aliases:[item.name,item.name_en,item.region,...item.aliases],detail:t(item.export_name,item.export_name_en),
        logo:null,category,open:()=>chooseInstalled(item)}
    }),
    ...catalog.formats.map(item=>{
      const label=bankTitle(item,t)
      const category = formatCategories.get(item.format_id)
        ?? (/\bcredit[ _-]+card\b/i.test(item.name) ? 'card' : 'bank')
      return {...label,id:item.format_id,logo:null,category,open:()=>chooseLocal(item)}
    })
  ]
  const items=institutions.filter(item=>(category==='all'||category===item.category)
    && words.every(term=>[item.name,item.detail,...item.aliases].some(v=>norm(v).includes(term))))
  return <div className="flex min-h-0 min-w-0 flex-col gap-3">
    <div className="relative mx-1 mt-1">
      <Search className="pointer-events-none absolute top-3 left-3 size-4 text-ink-3" aria-hidden="true"/>
      <Input ref={input} type="search" autoComplete="off" className="bg-bg-neutral pl-10"
        placeholder={t('搜索银行、机构或地区','Search banks or regions')} aria-label={t('银行或机构','Bank or institution')}
        value={query} onChange={e=>{setQuery(e.target.value);if(box.current)box.current.scrollTop=0}}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing)return
          if(e.key==='ArrowDown'){e.preventDefault();box.current?.querySelector('button')?.focus()}
          if(e.key==='Enter'&&items.length===1){e.preventDefault();box.current?.querySelector('button')?.click()}
        }}/>
    </div>
    <div role="group" aria-label={t('账户类型','Account type')} className="flex flex-wrap gap-1 px-1">
      {(Object.keys(categories) as Category[]).map(value=>{
        const {label,icon:Icon}=categories[value]
        return <Button key={value} type="button" size="sm" variant={category===value?'secondary':'ghost'}
          aria-pressed={category===value} onClick={()=>{
            setCategory(value)
            position.category=value
            if(box.current)box.current.scrollTop=0
          }}>
          <Icon aria-hidden="true"/>{t(label[0],label[1])}
        </Button>
      })}
    </div>
    <ul ref={box} className="m-0 min-h-0 list-none overflow-y-auto overscroll-contain p-1 scrollbar-thin" onKeyDown={e=>{
      if(!(e.target instanceof HTMLButtonElement)||!['ArrowDown','ArrowUp'].includes(e.key))return
      e.preventDefault()
      const li=e.target.parentElement
      if(e.key==='ArrowUp')(li?.previousElementSibling?.querySelector('button')??input.current)?.focus()
      else li?.nextElementSibling?.querySelector('button')?.focus()
    }}>
      {items.map(({id,name,detail,logo,category,open})=>{
        const Icon=categories[category].icon
        return <li key={id}>
          <button data-bank={id} type="button" onClick={()=>{
            Object.assign(position,{query,id,offset:box.current?.scrollTop});open()
          }} className="flex min-h-14 w-full items-center gap-3 rounded-input px-2 py-2 text-left hover:bg-bg-neutral focus-visible:outline-forest">
            {logo ? <ChannelLogo id={logo} size={36}/> :
              <span className="grid size-9 shrink-0 place-items-center rounded-input bg-chip-1 text-chip-1-ink"><Icon className="size-5" aria-hidden="true"/></span>}
            <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-0.5 wrap-anywhere">
              <strong className="text-body">{name}</strong>{detail&&<span className="text-table text-ink-2">{detail}</span>}
            </span>
            <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-ink-3"/>
          </button>
        </li>
      })}
    </ul>
    {!items.length&&<p role="status" className="m-0 px-2 text-sm text-ink-2">{t('没有匹配的机构','No matching institution')}</p>}
    <Button type="button" size="sm" variant="link" className="self-start px-1" onClick={()=>manual(query.trim())}>
      <Plus aria-hidden="true"/>{t('添加其他银行或机构','Add another bank or institution')}
    </Button>
  </div>
}
