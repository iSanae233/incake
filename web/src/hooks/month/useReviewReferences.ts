import { useCallback, useEffect, useRef, useState } from 'react'
import { accountsApi } from '../../api/accounts'
import { monthApi } from '../../api/months'
import { publicErrorMessage } from '../../api/errors'
import { readContext } from '../../api/readCache'
import { useReadRefresh } from '../../api/useRead'
import type { AccountGroup, Vocab, MonthDetail } from '../../api/types'
import type { PeriodEligibility } from '../../api/periodTypes'



export function useReviewReferences(month: string, monthState?: MonthDetail['state'], period?: PeriodEligibility | null) {
  const [accounts, setAccounts] = useState<AccountGroup[]>([]), [vocab, setVocab] = useState<Vocab | null>(null)
  const [accountsErr, setAccountsErr] = useState<string | null>(null), [accountsLoading, setAccountsLoading] = useState(false)
  const [fallback, setFallback] = useState<{month:string;state:MonthDetail['state'];period:PeriodEligibility|null}|null>(null)
  const mounted = useRef(true), accountsSequence = useRef(0), monthSequence = useRef(0), monthNow = useRef(month)
  monthNow.current = month
  useEffect(() => {mounted.current=true;return()=>{mounted.current=false;accountsSequence.current++;monthSequence.current++}},[])
  const reloadAccounts = useCallback(async () => {
    const sequence=++accountsSequence.current,context=readContext()
    const current=()=>mounted.current&&sequence===accountsSequence.current&&context===readContext()
    setAccountsLoading(true);setAccountsErr(null)
    try {const data=await accountsApi.accounts();if(!current())return null;setAccounts(data.groups);setVocab(data.vocab);return data}
    catch(e){if(current())setAccountsErr(publicErrorMessage(e, '暂时无法读取可用科目，请重试。'));return null}
    finally{if(current())setAccountsLoading(false)}
  },[])
  const readMonth=useCallback(async()=>{
    if(monthState!==undefined)return
    const sequence=++monthSequence.current,context=readContext()
    try {const data=await monthApi.month(month);if(mounted.current&&monthNow.current===month&&sequence===monthSequence.current&&context===readContext())setFallback({month,state:data.state,period:data.period})}catch{ }
  },[month,monthState])
  useEffect(()=>{void reloadAccounts()},[reloadAccounts]);useReadRefresh(reloadAccounts)
  useReadRefresh(readMonth)
  useEffect(()=>{setFallback(null);void readMonth();return()=>{monthSequence.current++}},[readMonth])
  return {accounts,vocab,accountsErr,accountsLoading,reloadAccounts,
    mstate:monthState??(fallback?.month===month?fallback.state:null),
    currentPeriod:period??(fallback?.month===month?fallback.period:null)}
}
