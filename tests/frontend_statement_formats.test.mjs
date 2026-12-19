import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from '../web/node_modules/vite/dist/node/index.js'
import tailwindcss from '../web/node_modules/@tailwindcss/vite/dist/index.mjs'
import { connectCdp, listenOnRandomPort, ownBrowser } from './frontend_alipayhk_runner.mjs'

const harness = String.raw`
import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { AppearanceProvider } from '/src/i18n.tsx'

import { Dialog, DialogContent, DialogTitle } from '/src/components/ui/dialog.tsx'
import { AccountLifecycle } from '/src/components/AccountLifecycle.tsx'
import { ManagedSources } from '/src/components/upload/ManagedSources.tsx'
import { CsvAccount } from '/src/components/setup/CsvAccount.tsx'
import { StatementFormats } from '/src/components/setup/StatementFormats.tsx'
import { TrialLayout } from '/src/components/setup/TrialLayout.tsx'
const bundled=${JSON.stringify(JSON.parse(readFileSync(new URL('../core/adapters/csv_trials.json',import.meta.url),'utf8')).formats)}
for(const row of bundled) row.can_import=row.template.columns.identity_check==null
import { StatementSourceBinding } from '/src/components/setup/StatementSourceBinding.tsx'
import { invalidateReads } from '/src/api/readCache.ts'
import '/src/styles/theme.css'
window.IS_REACT_ACT_ENVIRONMENT = true
const root = createRoot(document.querySelector('#root'))
const render = node => act(async () => root.render(node && <AppearanceProvider>{node}</AppearanceProvider>))
const tick = () => new Promise(resolve => setTimeout(resolve, 10))
const check = (ok, reason) => { if (!ok) throw Error(reason + ' ' + document.body.innerText) }
const has = part => document.body.innerText.includes(part)
const find = (text, selector = 'button', scope = document) => [...scope.querySelectorAll(selector)].find(n =>
  n.textContent.trim() === text && !n.closest('[inert],[data-closed]'))
const click = async el => { check(el, 'Missing control'); await act(async () => el.click()) }
async function until(test) {
  for (let i=0; i<100; i++) { if (test()) return; await act(tick) }
  check(false,'Timed out')
}

const dialog = () => document.querySelector('[role=dialog][data-open]')
const field = label => dialog()?.querySelector('[aria-label="'+label+'"]')
async function type(input,value) {
  check(input, 'Missing input')
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,value)
    input.dispatchEvent(new InputEvent('input',{bubbles:true,data:value,inputType:'insertText'}))
  })
}
async function select(label,value) {
  await click(field(label))
  await until(() => find(value,'[role=option]'))
  await click(find(value,'[role=option]'))
  await act(tick)
}

const format={format_id:'example-1',provider:'example',institution_id:'example',region:'UK',name:'纸银行',name_en:'Paper Bank',
  aliases:['cardboard'],product:'deposit',export_name:'月度账单',export_name_en:'Monthly',revision:2,mapping_sha256:'a'.repeat(64),
  installed_revision:null,compatible:true,withdrawn:false,changes:'改进日期读取',guide:'请导出月度账单',can_remove:false}
const account={account_id:'synthetic-id',name:'备用金',product:'deposit',currencies:['GBP'],start_month:'2027-02',can_link:true,binding:null}
const binding={provider:format.provider,format_id:format.format_id,mapping_revision:1,mapping_sha256:'b'.repeat(64),
  start_month:'2027-01',currency:'GBP',revision:'binding-1'}
const details=()=> <StatementSourceBinding formats accountId={account.account_id} disabled={false} providers={[]} onChanged={()=>{}}/>
const file=async(offline=false)=>{
  const input=dialog().querySelector('input[type=file]'+(offline?':not([accept])':'[accept]'))
  check(input&&!input.disabled,'File unavailable')
  const dt=new DataTransfer()
  dt.items.add(new File(['synthetic'],offline?'directory.zip':'synthetic.csv'))
  input.files=dt.files
  await act(async()=>input.dispatchEvent(new Event('change',{bubbles:true})))
}
let state,calls,intercept
window.fetch=async(url,init)=>{
  const op=url.replace('/api/statement-formats','')
  const body=init.body instanceof FormData?Object.fromEntries(init.body):JSON.parse(init.body||'{}')
  calls.push({op,body})
  const reply=intercept(op,body)
  if(reply)return reply
  if(op==='/preview')return Response.json({account_id:body.account_id,currency:body.currency,start_month:body.start_month,
    identity_hint:null,preview_token:'proof',inflow:'23.45',outflow:'1.00',record_count:2,
    preview_rows:[{booking_date:'2027-02-10',account_delta:'23.45'}]})
  if(op==='/confirm')return Response.json({account_id:body.account_id,upload_href:null})
  if(op==='/install')Object.assign(state.formats[0],{installed_revision:2,installed_mapping_sha256:format.mapping_sha256,can_remove:true})
  if(op==='/remove')Object.assign(state.formats[0],{installed_revision:null,installed_mapping_sha256:null,can_remove:false})
  if(op==='/import')Object.assign(state,{formats:[format],status:'ready'})
  return Response.json(state)
}
const operations=op=>calls.filter(c=>c.op===op)
const open=async(node=<StatementFormats mode="manage"/>,label='账单格式')=>{
  await render(node)
  await until(()=>find(label))
  await click(find(label))
  await until(dialog)
  if(label==='预览并关联'||label==='预览新版')await until(()=>find('选择账单')&&!find('选择账单').disabled)
  else if(label==='停用自动导入')await until(()=>find('确认停用')&&!find('确认停用').disabled)
  else await until(()=>{
    const refresh=find('检查更新','button',dialog())||find('Check for updates','button',dialog())
    return refresh&&!refresh.disabled
  })
}
const choose=async()=>{
  const first=()=>dialog().querySelector('li button')
  await until(()=>first()&&!first().disabled)
  await click(first())
  await until(()=>has('账单格式详情'))
  check(!/[·•｜丨|]/.test(dialog().innerText)&&!has('已检查更新')&&!has(format.guide)&&!has(format.changes),'Unexpected separators or notes')
}
const confirm=async(label='安装并关联')=>{
  check(find(label)?.disabled,'Missing explicit confirmation')
  await click(dialog().querySelector('[role=checkbox]'))
  await click(find(label))
}
window.runCases=async()=>{
  const cases=[]
  async function scenario(name,fn,locale='zh-CN'){
    await render(null)
    await act(async()=>invalidateReads(true))
    localStorage.setItem('ledger.appearance',JSON.stringify({locale,theme:'light'}))
    calls=[]
    state={status:'ready',check_due:false,revision:'dir',formats:[{...format}],accounts:[{...account}]}
    intercept=()=>null
    try{await fn();cases.push({name})}catch(error){cases.push({name,error:String(error.stack||error)})}
  }
  await scenario('bundled formats support offline preview without installing or linking',async()=>{
    state.status='empty'
    state.formats=[]
    const trial={format_id:'sample',name:'DE · Papier',source:'firefly',locator:'de/papier/default.json',
      can_import:false,has_header:true,needs_currency:true,date_example:'17/02/2026',assumptions:['identifier_order_unverified'],
      template:{delimiter:';',layout:{width:6,skip:0,footer:0,reverse:false},
        columns:{booking_date:1,delta:2,identity:3,identity_check:4}}}
    intercept=op=>op==='/trials'?Response.json({ready:true,digest:'digest',formats:[trial],sources:{}})
      :op==='/trial-preview'?Response.json({currency:'EUR',count:3,inflow:'3.25',outflow:'14.00',
          observed:{start:'2026-02-17',end:'2026-02-18'},sample:[{row:2,booking_date:'2026-02-17',account_delta:'-7.00'}]}):null
    await open()
    await click(find('社区 CSV 格式'))
    await until(()=>has('DE Papier'))
    await type(field('搜索银行、地区或来源'),'wise')
    check(has('无匹配格式'),'Search ignored')
    await type(field('搜索银行、地区或来源'),'papier de')
    await click(dialog().querySelector('li button'))
    check(!has('社区 CSV 格式') && dialog().innerText.split('DE Papier').length===2, 'Duplicate preview heading or format name')
    check(dialog().querySelectorAll('[data-csv-example] th').length===6&&!field('账户类型'),'Missing sample or premature fields')
    await file()
    await select('账户类型','存款账户')
    await type(field('币种代码'),'eur')
    check(find('预览').disabled,'Conditional mapping accepted without review')
    await click(dialog().querySelector('[role=checkbox]'))
    await click(find('预览'))
    await until(()=>has('支出 14.00'))
    check(!find('确认导入')&&!field('目标账户')&&has('仅预览'), 'Ambiguous layout offered import')
    check(has('前 1 笔') && has('账户变动') && !has('仅供试读'), 'Preview summary')
    const body=operations('/trial-preview')[0].body
    check(body.digest==='digest'&&body.currency==='EUR'&&body.confirmed==='yes'&&!body.account_id,'Trial fields')
    await type(field('币种代码'),'USD')
    check(!has('14.00')&&!operations('/install').length&&!operations('/confirm').length,'Stale preview or write')
    await click(find('返回'))
    check(has('1 种格式')&&has('社区 CSV 格式')&&!find('预览'),'Back lost search')
  })
  await scenario('community statement needs an explicit account, current preview and matching receipt', async()=>{
    state.formats=[]
    const entry={row:2,booking_date:'2027-02-17',account_delta:'-7.00',description:'Paper'}
    const trial={format_id:'test',name:'Paper CSV',source:'firefly',locator:'example',can_import:true,
      has_header:true,needs_currency:true,date_example:'17/02/2026',assumptions:[],
      template:{delimiter:',',layout:{width:3,skip:0,footer:0,reverse:false},columns:{booking_date:0,description:1,delta:2}}}
    const summary={format_id:'test',transaction_count:1,currency:'GBP',inflow:'0',outflow:'7.00',
      file_sha256:'file',binding_digest:'linked',mapping_sha256:'map',mapping_revision:1,
      observed:{start:entry.booking_date,end:entry.booking_date}}
    const review={account_id:account.account_id,month:'2027-02',product:'deposit',can_save:true,
      header:['Date','Name','Total'],entries:[entry],statement_summary:summary,preview_token:'ticket'}
    intercept=op=>op==='/trials'?Response.json({ready:true,digest:'digest',formats:[trial],sources:{}})
      :op==='/import-preview'?Response.json(review)
      :op==='/import-confirm'?Promise.reject(Error('lost'))
      :op==='/api/uploads/2027-02'?Response.json({month:'2027-02',channels:[{account_id:account.account_id,
        community_csv:true,file:{version:'saved'},statement_summary:summary}]}):null
    let saved=false
    await open(<StatementFormats mode="manage" returnMonth="2027-02" onChanged={ok=>{saved=ok}}/>)
    await click(find('社区 CSV 格式'))
    await until(()=>has('Paper CSV'))
    await click(dialog().querySelector('li button'))
    check(!find('确认导入')&&has('账单示例')&&!field('目标账户'),'Missing structure or early setup')
    await file()
    check(has('选择账户'),'Account was inferred')
    await select('目标账户','备用金 存款账户 GBP')
    await click(find('预览'))
    await until(()=>find('确认导入'))
    check(has('Total')&&has('Paper')&&has('7.00')&&!operations('/import-confirm').length,'No review')
    await file()
    check(!find('确认导入'),'Stale preview')
    await click(find('预览'))
    await until(()=>find('确认导入'))
    await click(find('确认导入'))
    await until(()=>saved)
    const requests=operations('/import-confirm')
    check(requests.length===1&&requests[0].body.preview_token==='ticket'&&requests[0].body.account_id===account.account_id,'Invalid import')
  })
  await scenario('every shipped layout has a synthetic example and returning keeps scroll and search',async()=>{
    await render(<>{bundled.map(f=><TrialLayout key={f.format_id} item={f}/>)}</>)
    const examples=[...document.querySelectorAll('[data-csv-example]')]
    check(examples.length===180&&examples.every((el,i)=>el.querySelectorAll('th').length===bundled[i].template.layout.width),'Misaligned columns')
    await render(null)
    intercept=op=>op==='/trials'?Response.json({ready:true,digest:'catalog',formats:bundled,sources:{}}):null
    await open()
    await click(find('社区 CSV 格式'))
    await until(()=>has('180 种格式'))
    const rows=()=>dialog().querySelectorAll('li')
    check(rows().length===180&&[...rows()].filter(el=>el.innerText.includes('仅预览')).length===2,'Importability boundary')
    const show=()=>field('查看示例 Crypto.com')
    show().scrollIntoView({block:'center'})
    const last=dialog().querySelector('ul').scrollTop
    await click(show())
    check(has('第 8 列')&&has('第 2 列')&&!has('UTF-8')&&!has('账户类型')&&!has('Timestamp'),'Synthetic example inaccurate')
    check(dialog().scrollWidth<=dialog().clientWidth+1,'Wide sample must scroll locally')
    await click(find('返回'))
    check(last>0&&dialog().querySelector('ul').scrollTop===last&&document.activeElement===show(),'Scroll or focus lost')
    await type(field('搜索银行、地区或来源'),'hsbc')
    await click(rows()[0].querySelector('button'))
    await click(find('返回'))
    check(field('搜索银行、地区或来源').value==='hsbc'&&!operations('/import-preview').length,'View example submitted or lost query')
  })
  await scenario('conflicting formats require a fresh explicit choice, including identical results',async()=>{
    const first=bundled.find(f=>f.name==='IE Bank of Ireland'), second=bundled.find(f=>f.locator==='au/ing/default.json')
    const entry={row:2,booking_date:'2027-02-17',account_delta:'-7.00',description:'Bookshop'}
    const summary={transaction_count:1,currency:'GBP',inflow:'0',outflow:'7.00',file_sha256:'file',binding_digest:'linked',
      mapping_sha256:'map',mapping_revision:1,observed:{start:entry.booking_date,end:entry.booking_date}}
    intercept=(op,b)=>op==='/trials'?Response.json({ready:true,digest:'digest',formats:[first,second],sources:{}})
      :op==='/import-preview'?Response.json({account_id:b.account_id,month:b.month,product:'deposit',can_save:true,
        entries:[entry],statement_summary:{...summary,format_id:b.format_id},preview_token:'fresh',replace_version:'old',
        format_conflicts:b.format_id===first.format_id?[{...second,fields:['direction']}]:[{...first,fields:[]}]})
      :op==='/import-confirm'?Response.json({account_id:b.account_id,version:'saved',statement_summary:{...summary,format_id:b.format_id}}):null
    await open(<StatementFormats mode="manage" returnMonth="2027-02"/>)
    await click(find('社区 CSV 格式'))
    await until(()=>has(first.name))
    await click(field('查看示例 '+first.name))
    await file()
    await select('目标账户','备用金 存款账户 GBP')
    const preview=async()=>{await click(find('预览'));await until(()=>find('确认替换'));check(find('确认替换').disabled,'Unconfirmed replacement enabled')}
    const ack=()=>dialog().querySelector('[data-format-conflicts] [role=checkbox]')
    await preview()
    check(has('收支方向')&&!operations('/import-confirm').length,'Direction warning missing')
    await click(ack())
    check(!find('确认替换').disabled,'Explicit review did not unblock')
    await file()
    await preview()
    await click(ack())
    await click(find('改用 AU ing default'))
    check(!ack()&&!find('确认替换')&&has('synthetic.csv'),'Changing format retained approval or lost file')
    await select('目标账户','备用金 存款账户 GBP')
    await preview()
    check(has('读取结果一致'),'Equivalent matches ignored')
    await click(ack())
    await click(find('确认替换'))
    const actions=operations('/import-confirm')
    check(actions.length===1&&actions[0].body.confirm_format_id===second.format_id&&actions[0].body.replace_version==='old'
      &&actions[0].body.preview_token==='fresh'&&!operations('/import-preview').some(x=>x.body.confirm_format_id),'Wrong confirmation payload')
  })
  await scenario('missing accounts allow trial and nested manual account creation without losing the file',async()=>{
    const row=bundled.find(f=>f.name==='Crypto.com')
    state.accounts=[]
    intercept=op=>op==='/trials'?Response.json({ready:true,digest:'digest',formats:[row],sources:{}})
      :op==='/api/setup?view=accounts'?Response.json({assets:[],managed_accounts:{rev:'initial',products:['deposit'],currencies:['EUR'],accounts:[]}})
      :op==='/trial-preview'?Response.json({currency:'EUR',count:1,inflow:'0',outflow:'14.00',observed:{start:'2026-02-17',end:'2026-02-17'},
        sample:[{row:2,booking_date:'2026-02-17',account_delta:'-14.00'}],format_conflicts:[{...row,fields:['description']}]})
      :null
    await open(<StatementFormats mode="manage" createAccount={CsvAccount}/>)
    await click(find('社区 CSV 格式'))
    await until(()=>has(row.name))
    await click(field('查看示例 '+row.name))
    await file()
    await until(()=>find('添加账户'))
    const parent=dialog()
    await click(find('添加账户'))
    const child=()=>[...document.querySelectorAll('[role=dialog][data-open]')].find(n=>n!==parent)
    await until(()=>child()?.querySelector('input[data-init-name]'))
    check(child().querySelector('input[data-init-name]').value===row.name,'Missing account context')
    await click(find('取消','button',child()))
    await until(()=>getComputedStyle(parent).visibility==='visible')
    check(has('synthetic.csv'),'Lost draft file on cancel')
    await select('账户类型','存款账户')
    await type(field('币种代码'),'eur')
    await click(find('预览'))
    await until(()=>has('支出 14.00'))
    check(has('差异在摘要')&&!find('确认导入')&&!operations('/import-confirm').length,'No target allowed write or lost conflicts')
  })
  await scenario('offline import restores local search without linking',async()=>{
    state.status='unconfigured'
    state.formats=[]
    await open()
    check(has('暂时无法获取目录')&&find('继续手动记录')&&find('导入离线目录'),'Missing fallback')
    await file(true)
    await until(()=>has('已导入离线目录'))
    check(operations('/import')[0].body.file.name==='directory.zip'&&has('纸银行')&&!operations('/install').length,'Unexpected write')
  })
  const localStatus={ready:'纸银行',offline:'暂时无法检查更新',empty:'尚未下载目录',expired:'目录已过期'}
  for(const status of Object.keys(localStatus)){
    await scenario(status+' directory stays local until an explicit update check',async()=>{
      state.status=status
      state.check_due=true
      if(status==='empty')state.formats=[]
      const browse=status==='offline'?()=>open(details(),'查找账单格式'):()=>open()
      await browse()
      check(!operations('/refresh').length,'Refreshed on open')
      check(has(localStatus[status]),'Missing local status')
      await type(field('搜索银行或机构'),'not found')
      check(!has('纸银行'),'Search ignored')
      await type(field('搜索银行或机构'),'cardboard UK csv')
      check(has('纸银行')===(status!=='empty'),'Wrong local results')
      for(const tab of ['已安装','可更新','全部'])await click(find(tab))
      check(!operations('/refresh').length,'Refreshed on search or tab change')
      await click(dialog().querySelector('[data-slot=dialog-close]'))
      await until(()=>!dialog())
      await browse()
      check(!operations('/refresh').length,'Refreshed on reopen')
      if(status==='offline')check(!find('导入离线目录'),'Wrong account actions')
      await click(find('检查更新'))
      await until(()=>!find('检查更新').disabled)
      check(operations('/refresh').length===1,'Manual refresh count')
    })
  }
  await scenario('picker installs without binding or creating an account',async()=>{
    let chosen
    await open(<StatementFormats mode="picker" product="deposit" onSelect={row=>{chosen=row}}/>,'查找账单格式')
    await choose()
    check(!find('选择账单')&&!find('导入离线目录'),'Wrong picker actions')
    await click(find('仅安装格式'))
    await until(()=>find('使用此格式'))
    await click(find('使用此格式'))
    check(chosen.installed_revision===2&&operations('/install').length===1&&!operations('/confirm').length,'Picker mutated account')
  })
  await scenario('existing account currency required, proof and file repeated on confirm',async()=>{
    state.accounts[0].currencies=['GBP','EUR']
    await open(details(),'查找账单格式')
    await choose()
    check(find('选择账单').disabled,'Guessed currency')
    await select('币种','EUR')
    await file()
    check(dialog()?.querySelector('[data-format-preview]')&&has('23.45')&&dialog().scrollWidth<=dialog().clientWidth+1,'Preview layout')
    await confirm()
    await until(()=>has('从 2027-02 起使用此格式'))
    const sent=operations('/confirm')[0].body
    check(sent.file.name==='synthetic.csv'&&sent.account_id===account.account_id&&sent.currency==='EUR'&&sent.action==='link'&&sent.preview_token==='proof'&&sent.mapping_sha256===format.mapping_sha256,'Missing proof')
  })
  await scenario('same names cannot expose opaque identifiers or guess ownership',async()=>{
    state.accounts.push({...account,account_id:'another-id'})
    await open()
    await choose()
    check(has('同名账户')&&!has('synthetic-id')&&!find('选择账单'),'Ambiguous choice')
  })
  await scenario('pending format opens its matching revision, stale token requires re-preview',async()=>{
    state.formats[0].installed_revision=2
    state.accounts[0].pending_format={provider:format.provider,revision:2,mapping_sha256:format.mapping_sha256}
    intercept=op=>op==='/confirm'?Response.json({detail:'stale'},{status:409}):null
    await open(details(),'预览并关联')
    await file()
    await confirm('关联到此账户')
    await until(()=>has('请重新预览'))
    check(!find('关联到此账户'),'Old token still active')
  })
  await scenario('update keeps pinned prior binding, verifies lost receipt without replay',async()=>{
    state.accounts[0].binding={...binding,withdrawn:true}
    state.formats[0].installed_revision=1
    intercept=(op,body)=>{
      if(op==='/confirm'){
        state.accounts[0].binding={...binding,revision:'binding-2',mapping_revision:2,start_month:body.start_month,mapping_sha256:format.mapping_sha256}
        throw Error('lost')
      }
    }
    await open(details(),'预览新版')
    await file()
    check(operations('/preview')[0].body.expected_binding==='binding-1','Unpinned')
    await confirm()
    await until(()=>has('从 2027-02 起使用此格式'))
    check(operations('/confirm').length===1&&operations('/confirm')[0].body.action==='update','Update replayed')
  })
  await scenario('stop receipt verified against target manual month',async()=>{
    state.accounts[0].binding=binding
    intercept=(op,body)=>{
      if(op==='/stop'){
        Object.assign(state.accounts[0],{binding:null,stop_month:body.start_month})
        throw Error('lost')
      }
    }
    await open(details(),'停用自动导入')
    await click(find('确认停用'))
    await until(()=>find('完成'))
    check(dialog().innerText.includes('起手动记录')&&operations('/stop')[0].body.expected_binding===binding.revision,'Missing stop')
  })
  await scenario('remove installed pin only after confirmation',async()=>{
    Object.assign(state.formats[0],{installed_revision:1,installed_mapping_sha256:binding.mapping_sha256,can_remove:true})
    await open()
    await choose()
    await click(find('移除本机格式'))
    check(!operations('/remove').length,'Early removal')
    await click(find('确认移除'))
    const body=operations('/remove')[0].body
    check(body.revision===1&&body.mapping_sha256===binding.mapping_sha256&&has('已从本机移除'),'Wrong pin')
  })
  await scenario('English search, withdrawn item and unsupported institution',async()=>{
    state.formats[0].withdrawn=true
    await open(undefined,'Statement formats')
    await type(field('Search banks or institutions'),'not found')
    check(has('No matching formats')&&find('Download template'),'Missing English fallback')
    await type(field('Search banks or institutions'),'Paper')
    await click(dialog().querySelector('li button'))
    check(has('withdrawn')&&!find('Install only')&&!find('Choose statement'),'Withdrawn item available')
  },'en')
  await scenario('old installed format usable offline independently of the latest listing',async()=>{
    state.status='offline'
    const {installed_revision,can_remove,provider,...base}=format
    Object.assign(state.formats[0],{installed_revision:1,installed_mapping_sha256:binding.mapping_sha256,
      installed_format:{...base,revision:1,mapping_sha256:binding.mapping_sha256,guide:'请导出旧版文件',changes:'初次上线'}})
    await open(details(),'查找账单格式')
    await click(find('已安装'))
    await choose()
    check(!has('请导出旧版文件')&&!has('初次上线')&&!has(format.guide)&&!has(format.changes),'Internal notes shown')
    await file()
    check(operations('/preview')[0].body.mapping_sha256===binding.mapping_sha256,'Newer package fetched')
    await click(find('最新版本'))
    check(!has(format.guide)&&!has(format.changes)&&!find('关联到此账户'),'Old trial leaked into latest')
    await click(find('已安装版本'))
    await file()
    await confirm('关联到此账户')
    check(operations('/confirm')[0].body.revision==='1'&&!operations('/install').length,'Wrong version confirmed')
  })
  await scenario('picker offers previously installed version, pending account resolves matching pin',async()=>{
    Object.assign(state.formats[0],{installed_revision:1,installed_mapping_sha256:binding.mapping_sha256})
    let selected
    await open(<StatementFormats mode="picker" onSelect={row=>{selected=row}}/>,'查找账单格式')
    await choose()
    await click(find('已安装版本'))
    await click(find('使用此格式'))
    check(selected.mapping_sha256===binding.mapping_sha256,'Selected latest')
    await render(null)
    await act(async()=>invalidateReads(true))
    state.accounts[0].pending_format={provider:format.provider,revision:1,mapping_sha256:binding.mapping_sha256}
    await open(details(),'预览并关联')
    check(find('选择账单')&&!has(format.guide),'Lost pending version')
  })
  await scenario('partial installation does not report account linked',async()=>{
    intercept=op=>{
      if(op==='/confirm'){
        state.formats[0].installed_revision=2
        state.revision='new'
        return Response.json({detail:'conflict'},{status:409})
      }
    }
    await open(details(),'查找账单格式')
    await choose()
    await file()
    await confirm()
    await until(()=>has('已安装，未关联'))
    check(!find('完成')&&!find('安装并关联'),'Offered stale receipt')
  })
  await scenario('account directory exposes management and manual action without a provider list',async()=>{
    const row={id:account.account_id,name:account.name,type:'bank',source:{kind:'manual'},beancount_accounts:[],
      capabilities:{},directory:{kind:'product',group:'bank',currency:'GBP',source_methods:[]},status:'active'}
    await render(<AccountLifecycle accounts={[row]} onChanged={()=>{}} formatManagement={<StatementFormats mode="manage"/>}/>)
    check(find('账单格式')&&!calls.length,'Directory checked before expansion')
    await click(document.querySelector('[data-account-row]'))
    await until(()=>has('手动记录'))
    check(find('查找账单格式')&&!find('关联账单来源'),'Missing manual action')
  })
  await scenario('unavailable monthly source checks without changing the month',async()=>{
    const row={...account,provider:format.provider,currency:'GBP',mode:'automatic',available:false,
      blocking:false,can_switch_mode:true,revision:'first'}
    let change
    await open(<ManagedSources sources={[row]} disabled={false} month={account.start_month}
      onChanged={value=>{change=value}}/>,'检查更新')
    await until(()=>operations('/refresh').length===1)
    await type(field('搜索银行或机构'),'missing')
    await click(find('继续手动记录'))
    check(change===false&&find('本月手动核对')&&!operations('/confirm').length,'Changed month on refresh')
  })
  await scenario('a delayed local snapshot enables manual checks without starting one',async()=>{
    state.check_due=true
    state.formats=[]
    state.status='empty'
    await render(details())
    await until(()=>has('手动记录'))
    let resolve
    intercept=op=>op===''?new Promise(finish=>{resolve=finish}):Response.json({...state,status:'unconfigured'})
    const trigger=find('查找账单格式')
    check(trigger.querySelector('svg')&&trigger.scrollWidth<=trigger.clientWidth+1,'Find action does not fit')
    await click(trigger)
    await until(()=>resolve)
    check(!operations('/refresh').length&&find('检查更新').disabled,'Refreshed before local read')
    await act(async()=>resolve(Response.json(state)))
    await until(()=>!find('检查更新').disabled)
    check(has('尚未下载目录')&&!operations('/refresh').length,'Refreshed after local read')
    await click(find('检查更新'))
    await until(()=>has('暂时无法获取目录'))
    await act(tick)
    check(operations('/refresh').length===1&&has('暂时无法获取目录'),'Late snapshot replaced the directory')
  })
  await scenario('nested picker hides the parent dialog and restores its draft',async()=>{
    await render(<Dialog defaultOpen><DialogContent aria-describedby={undefined}>
      <DialogTitle>添加账户</DialogTitle>
      <input aria-label="账户名称" defaultValue="备用金"/>
      <StatementFormats mode="picker"/>
    </DialogContent></Dialog>)
    const parent=dialog()
    await type(field('账户名称'),'保留草稿')
    await click(find('查找账单格式'))
    await until(()=>document.querySelectorAll('[role=dialog][data-open]').length===2)
    const child=[...document.querySelectorAll('[role=dialog][data-open]')].find(n=>n!==parent)
    await until(()=>getComputedStyle(parent).visibility==='hidden')
    check(getComputedStyle(child).visibility==='visible','Child hidden along with parent')
    await click(child.querySelector('[data-slot=dialog-close]'))
    await until(()=>getComputedStyle(parent).visibility==='visible')
    check(parent.querySelector('input').value==='保留草稿','Parent draft reset')
  })
  await scenario('masked identity hints retain only a protected suffix',async()=>{
    let hint
    intercept=op=>op==='/preview'?Response.json({account_id:account.account_id,currency:'GBP',start_month:account.start_month,
      identity_hint:hint,preview_token:'proof',record_count:1,inflow:'1',outflow:'0',preview_rows:[]}):null
    await open(details(),'查找账单格式')
    await choose()
    for(const [value,expected] of [['****1234','****1234'],['••••5678','****5678'],['****','****']]){
      hint=value
      await file()
      await until(()=>find('安装并关联'))
      check(has(expected)&&!has('••••')&&!dialog().querySelector('[role=checkbox]'),'Masked hint rejected')
    }
    for(const value of ['SYNTHETIC1234','****12345',['****1234']]){
      hint=value
      await file()
      await until(()=>dialog().querySelector('[role=alert]'))
      check(!has('1234')&&!find('安装并关联'),'Invalid hint shown')
    }
  })
  await scenario('wrong preview target rejected and ledger switch clears file',async()=>{
    intercept=op=>op==='/preview'?Response.json({account_id:'another',currency:'GBP',start_month:account.start_month,identity_hint:null,preview_token:'proof',record_count:1,inflow:'1',outflow:'0',preview_rows:[]}):null
    await open(details(),'查找账单格式')
    await choose()
    await file()
    check(!find('安装并关联')&&find('重新选文件'),'Wrong account accepted')
    intercept=()=>null
    await file()
    check(dialog()?.querySelector('[data-format-preview]'),'No trial')
    await act(async()=>invalidateReads(true))
    check(!dialog()&&!document.querySelector('[data-format-preview]')&&!operations('/confirm').length,'Leaked across ledgers')
  })
  await render(null)
  return cases
}
`

test('Statement formats in an isolated browser', { timeout: 60000 }, async t => {
  const web = fileURLToPath(new URL('../web/', import.meta.url))
  const executable = process.env.LEDGER_TEST_BROWSER
  assert.ok(executable, 'Set LEDGER_TEST_BROWSER to an installed Chromium browser')
  const work = await mkdtemp(path.join(tmpdir(), 'ledger-statement-formats-'))
  const controller = new AbortController()
  const deadline = setTimeout(() => controller.abort(Error('Statement formats browser deadline')), 55000)
  let server, lifecycle, socket, cdp
  t.after(async () => {
    clearTimeout(deadline)
    await lifecycle?.stop(cdp); cdp?.close(); socket?.close(); await server?.close()
    await rm(work, { recursive:true, force:true, maxRetries:5 })
  })
  server = await createServer({ configFile:false, root:web, cacheDir:path.join(work, 'vite'), logLevel:'error',
    resolve:{ alias:{ '@':path.join(web, 'src') } }, plugins:[tailwindcss(), {
      name:'statement-formats-recovery', resolveId:id => id === '/statement-formats-harness.tsx' ? id : null,
      load:id => id === '/statement-formats-harness.tsx' ? harness : null,
      configureServer(s) { s.middlewares.use('/statement-formats-test', (_req, res) => {
        res.setHeader('Content-Type', 'text/html')
        res.end('<div id="root"></div><script type="module" src="/statement-formats-harness.tsx"></script>')
      }) },
    }], server:{ host:'127.0.0.1', port:0, watch:null, hmr:false } })
  const { port } = await listenOnRandomPort(server)
  const browser = spawn(executable, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-background-networking', '--use-mock-keychain', '--password-store=basic', '--remote-debugging-port=0', '--user-data-dir=' + path.join(work, 'profile'), 'about:blank'],
    { windowsHide:true, stdio:['ignore', 'ignore', 'pipe'] })
  const failure = (message, cause) => new Error(message, cause ? { cause } : undefined)
  lifecycle = ownBrowser(browser, controller.signal, failure)
  socket = new WebSocket(await lifecycle.endpoint)
  cdp = connectCdp(socket, controller.signal, failure); await cdp.opened
  const { targetId } = await cdp.send('Target.createTarget', { url:'about:blank' })
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten:true })
  await cdp.send('Emulation.setDeviceMetricsOverride', { width:360, height:800, deviceScaleFactor:1, mobile:false }, sessionId)
  const navigate = await cdp.send('Page.navigate', { url:'http://127.0.0.1:' + port + '/statement-formats-test' }, sessionId)
  assert.ok(!navigate.errorText, navigate.errorText)
  const evaluate = async expression => {
    const out = await cdp.send('Runtime.evaluate', { expression, awaitPromise:true, returnByValue:true }, sessionId)
    assert.ok(!out.exceptionDetails, JSON.stringify(out.exceptionDetails))
    return out.result.value
  }
  for (let i = 0; !await evaluate('typeof window.runCases === "function"'); i++) {
    assert.ok(i < 100, 'Statement formats harness did not load')
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  for (const row of await evaluate('window.runCases()')) await t.test(row.name, () => assert.equal(row.error, undefined, row.error))
})
