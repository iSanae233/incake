import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, FileSpreadsheet } from 'lucide-react'
import { useI18n } from '../../i18n'
import { ApiError } from '../../api/errors'
import { acceptFirst, readFirst, type FirstPreview, type FirstStatement as Request } from '../../api/firstStatement'
import { readContext } from '../../api/readCache'
import type { ManagedAccountOptions, ManagedProduct } from '../../api/accountRegistration'
import { Field } from '../Field'
import { FilterSelect } from '../layout/FilterSelect'
import { Button } from '../ui/button'
import { Checkbox } from '../ui/checkbox'
import { Input } from '../ui/input'
import { DialogHeader, DialogTitle, DialogFooter } from '../ui/dialog'
import { DisclosureRow } from '../Collapse'
import { fieldLabel } from './instanceModel'
import type { Institution } from './InstitutionPicker'
import { bankTitle, type LocalDirectory } from './AccountBanks'
import { TrialLayout, type Trial } from './TrialLayout'
import { FirstRows, FirstTotals } from './FirstStatementRows'

export function FirstStatement({item,native,withoutFile,catalog,options,busy,setBusy,back,saved}:{
  item?:Trial; native?:Institution; withoutFile:()=>void; catalog:LocalDirectory; options:ManagedAccountOptions; busy:boolean
  setBusy:(b:boolean)=>void;back:(clear:boolean)=>void;saved:()=>void
}){
  const {t}=useI18n()
  const [label]=useState(()=>item?bankTitle(item,t):{
    name:t(native!.name,native!.channel.name_en||native!.name),detail:'',product:'deposit' as const})
  const channel=native?.channel.id
  const [identity,setIdentity]=useState<Record<string,string>>({})
  const identityFields=useMemo(()=>native&&channel!=='boc'&&channel!=='n26'
    ? (native.channel.needs??[]).filter(n=>!n.secret) : [],[native,channel])
  const needsIdentity=identityFields.length>0
  const available=!!native||catalog.ready
  const ext=native?'.pdf':'.csv'
  const max=native?8:4
  const [product,setProduct]=useState<ManagedProduct|''>(label.product)
  const [customName,setCustomName]=useState<string>()
  const sharedBank='sharedBank' in label ? label.sharedBank : undefined
  const productName=product==='credit_card'?t('信用卡','Credit card'):product==='deposit'?t('存款账户','Deposit account'):''
  const name=customName ?? (sharedBank ? [sharedBank,productName] : [label.name,label.detail]).filter(Boolean).join(' ')
  const [currency,setCurrency]=useState('')
  const [month,setMonth]=useState('')
  const [file,setFile]=useState<File>()
  const [showExample,example]=useState(false)
  const [encoding,setEncoding]=useState('utf-8-sig')
  const [decimal,setDecimal]=useState('.')
  const [confirmed,confirm]=useState(false)
  const [ack,setAck]=useState(false)
  const [error,setError]=useState('')
  const [uncertain,lock]=useState(false)
  const [attempt,retry]=useState(0)
  const [preview,setPreview]=useState<{request:Request; result?:FirstPreview; failure?:string}>()
  const input=useRef<HTMLInputElement>(null)
  const heading=useRef<HTMLHeadingElement>(null)
  const sending=useRef(false)
  const touched=useRef(false)
  const scope=readContext()
  const conditional=item?.assumptions.includes('currency_name_unverified')
  const source=item&&catalog.sources?.[item.source]
  const disabled=busy||uncertain
  const select=(next?:File)=>{
    if(!next||disabled||!available)return
    touched.current=true
    if(!next.name.toLowerCase().endsWith(ext)||!next.size||next.size>max*1024*1024){
      setError(next.size>max*1024*1024?t('文件超过 '+max+' MB。','File exceeds '+max+' MB.'):t('请选择非空 '+ext+' 文件。','Choose a non-empty '+ext+' file.'))
      return
    }
    setError('');setMonth('');setPreview(undefined);setFile(next);confirm(false);setAck(false);example(false)
    if (file && sharedBank) setProduct('')
    retry(n=>n+1)
  }
  useLayoutEffect(()=>{heading.current?.focus({preventScroll:true})},[showExample])
  const request=useMemo<Request|undefined>(()=>{
    if(!file||!product||!name.trim())return
    if(channel){
      if(identityFields.some(n=>!(n.optional&&!identity[n.key])&&!/^\d{4}$/.test(identity[n.key]??'')))return
      const identifiers=Object.fromEntries(identityFields.filter(n=>identity[n.key]).map(n=>[n.key,identity[n.key]]))
      return {...identifiers,file,channel,name:name.trim(),...(month?{month}:{})}
    }
    if(!item||(item.needs_currency&&!currency)||(conditional&&!confirmed))return
    return {file,format_id:item.format_id,digest:catalog.digest,product,name:name.trim(),encoding,decimal,
      ...(month?{month}:{}),...(item.needs_currency?{currency}:{}),...(conditional?{confirmed:'yes' as const}:{})}
  },[file,product,name,month,currency,confirmed,encoding,decimal,item,catalog.digest,conditional,attempt,channel,identityFields,identity])
  useEffect(()=>{
    setAck(false)
    if(!request){setPreview(undefined);return}
    let valid=true
    const timer=setTimeout(()=>{
      if(!valid||readContext()!==scope)return
      void readFirst(request).then(result=>{
        if(valid)setPreview({request,result})
      }).catch(reason=>{
        if(valid)setPreview({request,failure:reason instanceof ApiError&&reason.status>0&&reason.status<500
          ?t(reason.detail,'Check the statement, account type and currency.'):t('无法读取账单。','Could not read this statement.')})
      })
    },200)
    return ()=>{valid=false;clearTimeout(timer)}
  },[request,scope,t])
  const current=request&&preview?.request===request?preview:undefined
  const result=current?.result
  const conflicts=result?.format_conflicts??[]
  const direction=conflicts.some(c=>c.fields.includes('direction'))
  const canSave=!!result&&!!request&&!error&&!disabled&&(!conflicts.length||ack)
  const save=async()=>{
    if(!canSave||!request||!result||sending.current||readContext()!==scope)return
    sending.current=true;setBusy(true)
    try{
      await acceptFirst(request,result,ack)
      if(scope===readContext())saved()
    }catch(reason){
      if(scope!==readContext())return
      if(reason instanceof ApiError&&reason.status>0&&reason.status<500){
        setError(t(reason.detail,'The account or statement changed. Check it before trying again.'))
        setPreview({request,failure:''})
      }else{
        lock(true)
        setError(t('结果待核实，请关闭后刷新账户。','Close and refresh accounts to verify the result.'))
      }
    }finally{sending.current=false;setBusy(false)}
  }
  const button= <Button type="button" disabled={disabled||!available} variant={file?'link':'default'} size={file?'sm':'default'}
    onClick={()=>input.current?.click()}>{!file&&<FileSpreadsheet aria-hidden="true"/>}{file?t('更换文件','Change file'):t('选择首份账单','Choose first statement')}</Button>
  return <>
    <DialogHeader className="flex-row items-center gap-3 pr-9">
      <Button type="button" variant="link" className="h-7 px-0" disabled={busy} onClick={()=>back(touched.current)}>
        <ArrowLeft aria-hidden="true"/>{t('返回银行列表','Back to banks')}
      </Button>
      <DialogTitle ref={heading} tabIndex={-1} className="sr-only">{t('添加账户','Add account')}</DialogTitle>
    </DialogHeader>
    <div className="min-h-0 min-w-0 overflow-y-auto overscroll-contain px-1 py-1 scrollbar-thin" data-first-statement=""
      onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(e.dataTransfer.files.length===1)select(e.dataTransfer.files[0])
        else setError(t('一次选择一份账单。','Choose one statement at a time.'))}}>
      <input ref={input} aria-label={t('首份账单','First statement')} type="file" accept={native?'.pdf,application/pdf':'.csv,text/csv'} hidden disabled={disabled||!available}
        onChange={e=>{select(e.target.files?.[0]);e.target.value=''}}/>
      <div className="grid min-w-0 gap-3 sm:gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h3 className="m-0 min-w-0 text-body font-bold wrap-anywhere">{file?t('核对首份账单','Review first statement'):label.name}</h3>
          {!file&&<span className="text-table text-ink-2">{label.detail}</span>}
          {!file&&item&&<Button type="button" size="sm" variant="link" className="ml-auto px-0" onClick={()=>example(!showExample)}>
            {showExample?t('收起示例','Hide example'):t('查看示例','View example')}</Button>}
        </div>
        {showExample&&item&&<>
          <TrialLayout item={item}/>
          {source&&<DisclosureRow compact title={t('格式详情与许可','Format details and license')}>
            <div className="text-sm text-ink-2 wrap-anywhere">
              <p>{item.has_header?t('第 '+(item.template.layout.skip+1)+' 行是表头','Header on row '+(item.template.layout.skip+1)):t('无表头','No header')}</p>
              <p>{source.repository}　{source.commit}　{item.locator}</p><p>{source.changes}</p>
              <p className="whitespace-pre-wrap">{source.notice}</p>
            </div>
          </DisclosureRow>}
        </>}
        {!available&&<p className="m-0 text-sm text-warn" role="alert">{t('账单读取服务暂不可用。','Statement reader unavailable.')}</p>}
        {!file&&!showExample&&<div className="grid min-h-40 place-items-center rounded-input bg-bg-neutral p-4 text-sm text-ink-2">
          {t('拖入 '+(native?'PDF':'CSV')+' 账单','Drop a '+(native?'PDF':'CSV')+' statement here')}</div>}
        {file&&<div className="flex min-w-0 flex-wrap items-center gap-2">
          <FileSpreadsheet className="size-4 text-ink-3" aria-hidden="true"/><bdi className="min-w-0 wrap-anywhere text-sm">{file.name}</bdi>
          {result?.months.length===1&&!file.name.includes(result.month)&&<time className="text-sm text-ink-2">{result.month}</time>}{button}
        </div>}
        {error&&<div className="flex flex-wrap items-center gap-2 text-neg" role="alert">{error}
          {!uncertain&&file&&<Button type="button" variant="link" disabled={busy} onClick={()=>{setError('');retry(n=>n+1)}}>{t('重新核对','Check again')}</Button>}</div>}
        {file&&<>
          <div className="grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(8rem,100%),1fr))] items-end gap-3">
            <Field label={t('账户名称','Account name')}><Input aria-label={t('账户名称','Account name')} value={name} disabled={disabled}
              onChange={e=>setCustomName(e.target.value)}/></Field>
            {!label.product&&<Field label={t('账户类型','Account type')}><FilterSelect size="default" label={t('账户类型','Account type')}
              value={product} disabled={disabled} className="w-full" placeholder={t('选择类型','Choose type')}
              items={options.products.map(value=>({value,label:value==='credit_card'?t('信用卡','Credit card'):t('存款账户','Deposit account')}))}
              onChange={v=>setProduct(v==='deposit'||v==='credit_card'?v:'')}/></Field>}
            {identityFields.map(n=><Field key={n.key} label={fieldLabel(n)}>
              <Input value={identity[n.key]??''} maxLength={4} autoComplete="off" inputMode="numeric" disabled={disabled}
                placeholder={n.placeholder??''} onChange={e=>{const value=e.target.value.replace(/[^0-9]/g,'')
                  setIdentity(old=>({...old,[n.key]:value}))}}/>
            </Field>)}
            {item?.needs_currency&&<Field label={t('币种','Currency')}><FilterSelect size="default" label={t('币种','Currency')} value={currency}
              className="w-full" disabled={disabled} placeholder={t('选择币种','Choose currency')} items={options.currencies.map(value=>({value,label:value}))} onChange={setCurrency}/></Field>}
            {preview?.result&&preview.result.months.length>1&&<Field label={t('账单月份','Statement month')}><FilterSelect size="default"
              label={t('账单月份','Statement month')} value={month||preview.result.month} className="w-full" disabled={disabled}
              placeholder={t('选择月份','Choose month')} items={preview.result.months.map(value=>({value,label:value}))} onChange={setMonth}/></Field>}
          </div>
          {conditional&&<label className="flex items-start gap-2"><Checkbox checked={confirmed} disabled={disabled} onCheckedChange={confirm}/>
            {t('已核对账单使用三位字母币种代码','Currency codes use three letters')}</label>}
          {request&&!current&&<span role="status">{t('正在读取…','Reading…')}</span>}
          {current?.failure&&<div className="grid gap-2"><p className="m-0 text-neg" role="alert">{current.failure}</p>
            <div className="flex flex-wrap items-center gap-2">
              {!native&&<><FilterSelect label={t('编码','Encoding')} value={encoding} onChange={setEncoding} placeholder="UTF-8"
                items={[{value:'utf-8-sig',label:'UTF-8'},{value:'cp1252',label:'Windows-1252'}]}/>
              <FilterSelect label={t('小数点','Decimal mark')} value={decimal} onChange={setDecimal} placeholder="1.25"
                items={[{value:'.',label:'1.25'},{value:',',label:'1,25'}]}/></>}
              <Button size="sm" type="button" variant="link" onClick={()=>retry(n=>n+1)}>{t('重试','Retry')}</Button>
            </div></div>}
          {result&&<>
            {((result.identity_hint&&!needsIdentity)||!!result.statement_summary.outside_month_count)&&<div className="flex flex-wrap gap-3 text-sm text-ink-2">
              {result.identity_hint&&!needsIdentity&&<bdi>{result.identity_hint}</bdi>}
              {!!result.statement_summary.outside_month_count&&<span className="text-warn">{t('已排除其他月份 ','Outside this month ')+result.statement_summary.outside_month_count}</span>}
            </div>}
            <FirstRows key={result.preview_token} result={result}/>
            {item?.template.layout.reverse&&<p className="m-0 text-sm text-warn">{t('文件中的正数表示支出。','Positive amounts in the file are outflows.')}</p>}
            {!!conflicts.length&&<label className="flex items-start gap-2 text-warn">
              <Checkbox disabled={disabled} checked={ack} onCheckedChange={setAck}/>
              {direction?t('不同读法会颠倒收支。我已核对原账单的收支方向。','Other formats reverse the signs. I checked the direction against the original.'):
              t('多种格式可读。我已核对银行和交易明细。','Several formats can read this file. I checked the bank and transactions.')}
            </label>}
          </>}
        </>}
      </div>
    </div>
    <DialogFooter className="flex-row flex-wrap items-center justify-between gap-3 sm:justify-between">
      {result?<FirstTotals result={result}/>:native&&!file?
        <Button type="button" variant="link" size="sm" onClick={withoutFile}>{t('暂不选账单','Add without a statement')}</Button>:<span/>}
      {file?<Button className="ml-auto" disabled={!canSave} type="button" loading={busy} onClick={()=>void save()}>{t('添加账户并导入','Add account and import')}</Button>:button}
    </DialogFooter>
  </>
}
