import { useCallback, useEffect, useRef, useState } from 'react'
import { monthApi } from '../../api/months'
import { accountsApi } from '../../api/accounts'
import { ApiError, publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { useReadRefresh } from '../../api/useRead'
import type { IdentifyResult, UploadMonthState } from '../../api/types'
import type { HostedIdentify } from '../../components/upload/uploadModel'



export function useUploadData(month: string, showStandaloneNext: boolean, identify?: HostedIdentify, onChanged?: (changed:boolean)=>void) {
  const contextAtRender=readContext(),uploadKey=`${contextAtRender}:${month}`
  const [read,setRead]=useState<{key:string;data?:UploadMonthState;error?:string;loading:boolean}>()
  const uploads=read?.key===uploadKey?read:undefined
  const [err,setErr]=useState<string|null>(null)
  const [ownIdent,setIdent]=useState<IdentifyResult|null>(null),[ownRecheck,setRecheck]=useState(false),[identBusy,setIdentBusy]=useState(false)
  const [closedKey,setClosedKey]=useState<string|null>(null),[chanNames,setChanNames]=useState<Map<string,string>>(()=>new Map())
  const alive=useRef(true),monthNow=useRef(month),uploadsSeq=useRef(0),monthSeq=useRef(0),identifySeq=useRef(0)
  monthNow.current=month
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;uploadsSeq.current++;monthSeq.current++;identifySeq.current++}},[])
  const reload=useCallback(async()=>{
    const active=()=>alive.current&&monthNow.current===month&&contextAtRender===readContext()
    if(!active())return
    const seq=++uploadsSeq.current
    const current=()=>active()&&seq===uploadsSeq.current
    setRead(old=>({...(old?.key===uploadKey?old:{}),key:uploadKey,loading:true}))
    try{
      const data=await monthApi.uploads(month)
      if(data?.month!==month)throw new Error('Wrong upload month')
      if(current())setRead({key:uploadKey,data,loading:false})
    }catch(e){
      if(current())setRead(old=>({...(old?.key===uploadKey?old:{}),key:uploadKey,error:publicErrorMessage(e,''),loading:false}))
    }
  },[month,contextAtRender,uploadKey])
  const readMonth=useCallback(async()=>{
    if(!showStandaloneNext||contextAtRender!==readContext())return
    const seq=++monthSeq.current
    try{
      const data=await monthApi.month(month)
      if(alive.current&&monthNow.current===month&&seq===monthSeq.current&&contextAtRender===readContext())
        setClosedKey(data.state==='closed'?uploadKey:null)
    }catch{}
  },[month,showStandaloneNext,contextAtRender,uploadKey])
  useEffect(()=>{void reload()},[reload]);useEffect(()=>{void readMonth()},[readMonth])
  useReadRefresh(()=>Promise.all([reload(),readMonth()]))
  useEffect(()=>{setIdent(null);setRecheck(false);setErr(null);identifySeq.current++;setIdentBusy(false)},[uploadKey])
  useEffect(() => {
    let active = true
    setChanNames(new Map())
    void accountsApi.catalog().then(d => {
      if (active && contextAtRender === readContext()) setChanNames(new Map(d.channels.map(c => [c.id,c.name])))
    }).catch(() => {})
    return () => { active = false }
  }, [contextAtRender])
  const hosted=Boolean(identify),ident=identify?.result ?? ownIdent,recheck=identify?identify.recheck:ownRecheck
  const blockedBefore=ownIdent?.blocking===true
  const touched=useCallback((changed:boolean)=>{
    if(!alive.current||monthNow.current!==month||contextAtRender!==readContext())return
    if(changed){if(!hosted&&blockedBefore)setRecheck(true);setIdent(null);identifySeq.current++;setIdentBusy(false)}
    void reload();onChanged?.(changed)
  },[hosted,blockedBefore,reload,onChanged,month,contextAtRender])
  const runIdentify=()=>{
    const seq=++identifySeq.current,context=readContext()
    const current=()=>alive.current&&monthNow.current===month&&seq===identifySeq.current&&context===readContext()
    setIdentBusy(true);setErr(null)
    void monthApi.identify(month).then(result=>{if(current()){setIdent(result);setRecheck(false)}}).catch((e:ApiError)=>{if(current())setErr(e.detail)}).finally(()=>{if(current())setIdentBusy(false)})
  }
  return {st:uploads?.data,readError:uploads?.error,readBusy:uploads?.loading,reload,
    err,ident,recheck,hosted,closed:closedKey===uploadKey,chanNames,identBusy,touched,runIdentify}
}
