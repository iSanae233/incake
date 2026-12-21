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

import { AddAccount } from '/src/components/setup/AddAccount.tsx'
import { AccountLifecycle } from '/src/components/AccountLifecycle.tsx'
import { SettingsMenu } from '/src/components/layout/SettingsMenu.tsx'
const bundled=${JSON.stringify(JSON.parse(readFileSync(new URL('../core/adapters/csv_trials.json',import.meta.url),'utf8')).formats)}
for(const row of bundled) row.can_import=row.template.columns.identity_check==null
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
const labeledInput = label => find(label,'label',dialog())?.querySelector('input')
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


const native={id:'boc',name:'中国银行',name_en:'Bank of China',region:'国内',kind:'file',instance_mode:'tail',role:'source',needs:[]}
const options={rev:'r1',currencies:['GBP','SGD','USD','EUR','CNY'],products:['deposit','credit_card'],accounts:[]}
const list=()=>dialog()?.querySelectorAll('[data-bank]')??[]
const choose=async id=>click(dialog()?.querySelector('[data-bank="'+id+'"]'))
const back=async()=>{await click(find('返回银行列表'));await until(()=>list().length>0)}
const input=()=>dialog()?.querySelector('input[type=file]')
async function file(name='test.csv'){
 const t=new DataTransfer()
 t.items.add(new File(['synthetic'],name))
 const current=input()
 check(current&&!current.disabled,'File not selectable')
 current.files=t.files
 await act(async()=>current.dispatchEvent(new Event('change',{bubbles:true})))
}
const button=()=>find('添加账户并导入')
const calls=[]
let saves=0,intercept=()=>undefined
const multi=[{currency:'EUR',transaction_count:1,inflow:'100',outflow:'0'},
 {currency:'USD',transaction_count:1,inflow:'0',outflow:'100'}]
function preview(data,many=false){
 const code=data.currency||'GBP'
 const base={can_save:true,name:data.name,month:data.month||'2026-08',months:['2026-07','2026-08'],product:data.product||'deposit',
   currency_mode:many?'multi':'single',currencies:many?['EUR','USD']:[code],identity_hint:null,preview_token:'proof-'+data.name,
   statement_summary:{currency:many?null:code,transaction_count:2,format_id:data.format_id,file_sha256:'sample',
      ...(many?{currency_totals:multi}:{inflow:'100.00',outflow:'100.00'})}}
 return {...base,entries:[{row:1,booking_date:base.month+'-17',account_delta:'100',description:'Salary',currency:many?'EUR':code},
  {row:2,booking_date:base.month+'-18',account_delta:'-100',description:'Lunch',currency:many?'USD':code}]}
}
const confirmations=()=>calls.filter(c=>c.path==='/registration-confirm')
window.fetch=async(url,init={})=>{
 const path=url.replace('/api/statement-formats','')
 const data=init.body instanceof FormData?Object.fromEntries(init.body)
   :typeof init.body==='string'?JSON.parse(init.body):{}
 calls.push({path,data})
 const custom=intercept(path,data)
 if(custom)return custom
 if(path==='/trials')return Response.json({ready:true,digest:'sig',formats:bundled,sources:{}})
 if(path==='/registration-preview')return Response.json(preview(data,!!data.channel))
 if(path==='/registration-confirm')return Response.json({...preview(data,!!data.channel),account_id:'acct-0005'},{status:201})
 throw Error('Unexpected path '+path)
}
const preference = label => find(label, '[role=menuitemradio]')
window.openAppearanceSettings = async () => {
  await render(null)
  await render(<SettingsMenu appearanceOnly/>)
  await click(document.querySelector('button[aria-label="设置"]'))
  await until(() => preference('浅色'))
  await act(async () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
}
window.pickAppearance = label => click(preference(label))
window.closeAppearanceSettings = async () => { await render(null) }
window.appearanceIsChecked = label => preference(label)?.getAttribute('aria-checked') === 'true'

window.runCases=async()=>{
 const cases=[]
 const storedAppearance=localStorage.getItem('ledger.appearance')
 async function scenario(name,fn,locale='zh-CN'){
  await render(null);await act(async()=>invalidateReads(true))
  calls.length=0;saves=0;intercept=()=>undefined
  localStorage.setItem('ledger.appearance',JSON.stringify({locale,theme:'light'}))
  try{
   await render(<AddAccount st={{assets:[],managed_accounts:options}} cat={[native]} onAdded={()=>saves++}/>)
   await click(find(locale==='en'?'Add account':'添加账户'));await until(()=>list().length===179)
   await fn()
   cases.push({name})
  }catch(e){cases.push({name,error:String(e.stack||e).slice(0,1200)})}
 }
 await scenario('One bank search includes native and importable formats only',async()=>{
  check(!has('社区 CSV')&&!has('查找账单格式')&&!has('仅预览'),'Source controls exposed')
  check(![...list()].some(e=>['trial-firefly-676d752e2435','trial-firefly-4ad4646276c5'].includes(e.dataset.bank)),'Ambiguous rule')
  const q=field('银行或机构')
  await type(q,'新加坡 汇丰')
  check(list().length===2&&has('储蓄账户')&&has('信用卡'),'Chinese alias mismatch')
  await choose('sg-hsbc-savings')
  await click(find('查看示例'));check(dialog().querySelectorAll('th').length===4&&!has('列的用途'),'Wrong example')
  await back();check(field('银行或机构').value==='新加坡 汇丰','Lost browsing position')
  await choose('sg-hsbc-savings');await file('bad.pdf')
  check(has('非空')&&!button(),'Wrong format accepted')
  await back();check(!field('银行或机构').value,'Old selection remains')
  await choose('native-boc')
  check(!has('bad.pdf')&&!has('移除文件')&&!button()&&input().accept.includes('.pdf'),'File crossed banks')
  check(calls.every(c=>c.path==='/trials'),'Read or wrote unexpectedly')
 })
 await scenario('Currency selection, fresh preview and explicit one-step create',async()=>{
  await choose('sg-hsbc-savings');await file()
  check(button()?.disabled&&field('币种')&&!field('目标账户'),'Single currency not required')
  await select('币种','SGD')
  await until(()=>button()&&!button().disabled)
  check(has('Lunch')&&has('SGD')&&!confirmations().length,'Incomplete preview')
  await type(field('账户名称'),'旅行储蓄')
  check(button().disabled,'Old result still valid')
  await until(()=>!button().disabled)
  await select('账单月份','2026-07')
  await until(()=>!button().disabled&&has('07-17'))
  await click(button());await until(()=>saves===1)
  const sent=confirmations()
  check(sent.length===1&&sent[0].data.preview_token==='proof-旅行储蓄'&&sent[0].data.currency==='SGD'
    &&sent[0].data.month==='2026-07'&&!sent[0].data.account_id,'Wrong statement receipt')
 })
 await scenario('Multi-currency PDF never asks to collapse the account into one currency',async()=>{
  await choose('native-boc');await file('test.pdf')
  await until(()=>button()&&!button().disabled)
  check(!field('币种')&&has('USD')&&has('EUR')&&!has('200.00'),'Mixed units')
  await click(button());await until(()=>saves===1)
  const sent=confirmations()[0].data
  check(sent.channel==='boc'&&!sent.currency&&!sent.format_id&&!sent.product,'Leaked CSV fields into native registration')
 })
 await scenario('Reject changed bank, mixed totals and untrusted receipts',async()=>{
  intercept=(p,d)=>p==='/registration-preview'?Response.json({...preview(d),name:'another'}):undefined
  await choose('sg-hsbc-savings');await file();await select('币种','SGD')
  await until(()=>has('无法读取账单'))
  check(button().disabled&&!confirmations().length,'Mismatched preview accepted')
  await back();await choose('native-boc')
  intercept=(p,d)=>p==='/registration-preview'?Response.json({...preview(d,true),statement_summary:{currency:null,transaction_count:2,currency_totals:[multi[0],multi[0]]}}):undefined
  await file('other.pdf');await until(()=>has('无法读取账单'))
  check(button().disabled&&!confirmations().length,'Unbalanced summary accepted')
  intercept=(p,d)=>p==='/registration-confirm'?Response.json({...preview(d,true),account_id:'acct-0005',month:'2025-01'}):undefined
  await click(find('重试'));await until(()=>!button().disabled);await click(button())
  await until(()=>has('结果待核实'));check(!saves&&button().disabled,'Bad receipt permitted re-submit')
 })
 await scenario('Conflicting directions require explicit review; returning clears the entire draft',async()=>{
  intercept=(p,d)=>p==='/registration-preview'?Response.json({...preview(d),format_conflicts:[{format_id:'other',name:'Other',fields:['direction']}]}):undefined
  await choose('sg-hsbc-savings');await file();await select('币种','SGD')
  await until(()=>has('颠倒收支'));check(button().disabled,'Conflict silently accepted')
  await click(dialog().querySelector('[role=checkbox]'))
  check(!button().disabled,'Explicit choice ignored')
  await back();await choose('sg-hsbc-card')
  check(!button()&&!has('test.csv')&&!field('币种')&&!confirmations().length,'File reused across accounts')
 })
 await scenario('A known bank can be added manually with a note and no suffix',async()=>{
  const path='/api/setup/managed-accounts'
  intercept=(url,data)=>url===path?Response.json({...data,account_id:'acct-0007'},{status:201}):undefined
  await choose('native-boc')
  await click(find('Add without a statement'))
  await click(field('Start date'))
  await until(()=>document.querySelector('button[aria-label="Previous month"]'))
  await click(document.querySelector('button[aria-label="Previous month"]'))
  const day=[...document.querySelectorAll('[data-calendar-cell]')].find(cell=>cell.textContent==='15')
  const startDate=day?.getAttribute('aria-label')
  await click(day)
  await type(labeledInput('Note (optional)'),'Family spending')
  await click(find('Record manually'))
  check(labeledInput('Account name')?.value==='Bank of China','The bank name was not prefilled')
  check(document.activeElement===field('Account type'),'The manual form did not focus the account type')
  check(dialog().scrollWidth<=dialog().clientWidth,'The manual account form overflows the dialog')
  check(!input()&&!labeledInput('Card last four digits'),'Manual entry requires statement details')
  check(field('Start date')?.textContent.trim()===startDate&&labeledInput('Note (optional)')?.value==='Family spending',
    'Switching to manual entry lost the start date or note')
  await select('Account type','Credit card')
  await select('Currency','CNY')
  await type(labeledInput('Account name'),'Bank of China - family card')
  await click(find('Back','button',dialog()))
  await type(labeledInput('Note (optional)'),'Household spending')
  await click(find('Record manually'))
  check(labeledInput('Account name')?.value==='Bank of China - family card','Returning to manual entry lost its draft')
  await click(find('Add','button',dialog()))
  await until(()=>saves===1)
  const saved=calls.find(call=>call.path===path)?.data
  check(saved?.name==='Bank of China - family card'&&saved.note==='Household spending'
    &&saved.product==='credit_card'&&saved.start_date===startDate&&!('tail' in saved),'Manual account details were not submitted correctly')
 },'en')
 await scenario('Selecting a bank again starts a new manual draft',async()=>{
  await choose('native-boc')
  await click(find('Record manually'))
  await select('Account type','Deposit account')
  await select('Currency','CNY')
  await type(labeledInput('Opening balance CNY'),'125')
  await click(find('Back','button',dialog()))
  await click(find('Back to banks','button',dialog()))
  await until(()=>list().length>0)
  await choose('native-boc')
  await click(find('Record manually'))
  check(has('Choose account type')&&!labeledInput('Opening balance CNY')&&find('Add','button',dialog())?.disabled,
    'A newly selected bank retained the old manual draft')
 },'en')
 await scenario('Account details display the note and let the user clear it',async()=>{
  const account={id:'acct-0007',name:'Family card with an existing name that exceeds the current sixty character rename limit',
   note:'Family spending',type:'credit',currency:'CNY',
   status:'active',beancount_accounts:['Liabilities:Managed:M123'],source:{kind:'manual'},
   capabilities:{can_rename:true},directory:{kind:'product',group:'credit'}}
  const path='/api/accounts/id/'+account.id
  intercept=(url,data)=>url===path?Response.json({...account,...data}):undefined
  const second={...account,id:'acct-0008',note:'Travel spending',beancount_accounts:['Liabilities:Managed:M456']}
  await render(<AccountLifecycle accounts={[account,second]} onChanged={()=>saves++}/>)
  const row=id=>document.querySelector('[data-account-row="'+id+'"]')
  check(row(account.id)?.textContent.includes(account.note)&&row(second.id)?.textContent.includes(second.note),
    'Accounts with the same name did not show their own notes')
  await click(row(account.id)?.querySelector('button[aria-label="More actions for '+account.name+'"]'))
  await until(()=>find('Account details','[role=menuitem]'))
  await click(find('Account details','[role=menuitem]'))
  await until(()=>dialog()?.textContent.includes(account.note))
  await click(find('Edit account','button',dialog()))
  await until(()=>labeledInput('Note (optional)')?.value===account.note)
  await type(labeledInput('Note (optional)'),'')
  await click(find('Save','button',dialog()))
  await until(()=>saves===1)
  const fields=calls.find(call=>call.path===path)?.data
  check(fields?.note===''&&!('name' in fields),'Clearing the note also updated the name')
 },'en')
 if(storedAppearance===null)localStorage.removeItem('ledger.appearance')
 else localStorage.setItem('ledger.appearance',storedAppearance)
 return cases
}
`
test('Account registration in an isolated browser', { timeout: 60000 }, async t => {
  const web = fileURLToPath(new URL('../web/', import.meta.url))
  const executable = process.env.LEDGER_TEST_BROWSER
  assert.ok(executable, 'Set LEDGER_TEST_BROWSER to an installed Chromium browser')
  const work = await mkdtemp(path.join(tmpdir(), 'ledger-first-statement-'))
  const controller = new AbortController()
  const deadline = setTimeout(() => controller.abort(Error('Account registration browser deadline')), 55000)
  let server, lifecycle, socket, cdp
  t.after(async () => {
    clearTimeout(deadline)
    await lifecycle?.stop(cdp); cdp?.close(); socket?.close(); await server?.close()
    await rm(work, { recursive:true, force:true, maxRetries:5 })
  })
  server = await createServer({ configFile:false, root:web, cacheDir:path.join(work, 'vite'), logLevel:'error',
    resolve:{ alias:{ '@':path.join(web, 'src') } }, plugins:[tailwindcss(), {
      name:'first-statement-recovery', resolveId:id => id === '/first-statement-harness.tsx' ? id : null,
      load:id => id === '/first-statement-harness.tsx' ? harness : null,
      configureServer(s) { s.middlewares.use('/first-statement-test', (_req, res) => {
        res.setHeader('Content-Type', 'text/html')
        res.end('<div id="root"></div><script type="module" src="/first-statement-harness.tsx"></script>')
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
  await cdp.send('Emulation.setDeviceMetricsOverride', { width:390, height:800, deviceScaleFactor:1, mobile:false }, sessionId)
  const navigate = await cdp.send('Page.navigate', { url:'http://127.0.0.1:' + port + '/first-statement-test' }, sessionId)
  assert.ok(!navigate.errorText, navigate.errorText)
  const evaluate = async expression => {
    const out = await cdp.send('Runtime.evaluate', { expression, awaitPromise:true, returnByValue:true }, sessionId)
    assert.ok(!out.exceptionDetails, JSON.stringify(out.exceptionDetails))
    return out.result.value
  }
  for (let i = 0; !await evaluate('typeof window.runCases === "function"'); i++) {
    assert.ok(i < 100, 'Account registration harness did not load')
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  for (const row of await evaluate('window.runCases()')) await t.test(row.name, () => assert.equal(row.error, undefined, row.error))

  await t.test('Follow system updates the theme and persists the preference', async () => {
    const emulate = value => cdp.send('Emulation.setEmulatedMedia', {
      features: [{ name: 'prefers-color-scheme', value }],
    }, sessionId)
    const applied = () => evaluate('document.documentElement.dataset.theme')
    const stored = () => evaluate('JSON.parse(localStorage.getItem("ledger.appearance")).theme')
    const expectTheme = async expected => {
      for (let i=0; i<50; i++) {
        if (await applied() === expected) return
        await new Promise(resolve => setTimeout(resolve, 20))
      }
      assert.equal(await applied(), expected)
    }

    await emulate('dark')
    await evaluate('window.openAppearanceSettings()')
    assert.equal(await applied(), 'light')
    await evaluate('window.pickAppearance("跟随系统")')
    assert.equal(await applied(), 'dark')
    assert.equal(await stored(), 'system')
    assert.equal(await evaluate('window.appearanceIsChecked("跟随系统")'), true)
    await emulate('light')
    await expectTheme('light')
    assert.equal(await stored(), 'system')

    await evaluate('window.openAppearanceSettings()')
    assert.equal(await evaluate('window.appearanceIsChecked("跟随系统")'), true)
    await emulate('dark')
    await expectTheme('dark')
    await evaluate('window.pickAppearance("深色")')
    await emulate('light')
    await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    assert.equal(await applied(), 'dark')
    assert.equal(await stored(), 'dark')
    assert.equal(await evaluate('window.appearanceIsChecked("深色")'), true)
  })

  await t.test('Desktop bridge saves the system preference and restores the selection', async () => {
    await evaluate(`
      window.deviceAppearance = { locale: 'zh-CN', theme: 'light' }
      window.pywebview = { api: { appearance_preferences: async value => {
        if (value) window.deviceAppearance = value
        return window.deviceAppearance
      } } }
      window.openAppearanceSettings()
    `)
    await evaluate('window.pickAppearance("跟随系统")')
    assert.equal(await evaluate('window.deviceAppearance.theme'), 'system')
    await evaluate('window.openAppearanceSettings()')
    assert.equal(await evaluate('window.appearanceIsChecked("跟随系统")'), true)
    assert.equal(await evaluate('document.documentElement.dataset.theme'), 'light')
    await evaluate('window.closeAppearanceSettings()')
  })
})
