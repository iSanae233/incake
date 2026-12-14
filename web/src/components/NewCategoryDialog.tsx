import { useI18n } from "../i18n"
import { TransactionForm } from './TransactionForm'







import { useEffect, useRef, useState, type RefObject } from 'react'

import { accountsApi } from '../api/accounts'
import { ApiError } from '../api/errors'
import { readContext } from '../api/readCache'
import type { AccountBadRequest, AccountCreated, AccountCreationSide, Vocab } from '../api/types'
import { formErrorAttrs, enterSubmits } from '../lib/form'
import { toast } from '../lib/notifications'
import { TOAST_SHORT, toastUnexpectedFailure } from '../lib/toast'
import { Field } from './Field'
import { Banner } from './layout/Banner'
import { Button } from './ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from './ui/dialog'
import { Input } from './ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select'

export function NewCategoryDialog({
  side, allowedSides, vocab, open, onOpenChange, onCreated, initialName, initialL1, returnFocus,
}: {
  side: AccountCreationSide | null
  allowedSides?: ('exp' | 'inc')[]
  vocab: Vocab | null
  open: boolean
  onOpenChange: (v: boolean) => void
   
  onCreated: (result: AccountCreated) => void
  initialName?: string
   
  initialL1?: string
  returnFocus?: RefObject<HTMLElement | null>
}) {
  const { t: uiText } = useI18n()
  const [currentVocab, setCurrentVocab] = useState(vocab)
  const [l1, setL1] = useState('')
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [matches, setMatches] = useState<string[]>([])
  const [field, setField] = useState<string | undefined>(undefined)
  const [busy, setBusy] = useState(false)
   
  const [snippet, setSnippet] = useState<{ text: string; why?: string } | null>(null)
  const [selectedSide, setSelectedSide] = useState(side)
  const generation = useRef(0)
  const inFlight = useRef(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const choices: AccountCreationSide[] = allowedSides ?? (side ? [side] : [])
  const counterAccount = side === 'counter'
  const words = selectedSide && selectedSide !== 'counter' ? currentVocab?.[selectedSide] ?? [] : []
  const subject = counterAccount ? uiText('往来对象', 'Counterparty') : uiText('类别', 'Category')

  useEffect(() => { setCurrentVocab(vocab) }, [vocab])

  useEffect(() => {
    if (!open) return
    generation.current++
    inFlight.current = false
    setBusy(false)
    setSelectedSide(side ?? null)
    const initialWords = side && side !== 'counter' ? vocab?.[side] ?? [] : []
    setL1(initialL1 && initialWords.includes(initialL1) ? initialL1 : '')
    setName(initialName ?? '')
    setNote('')
    setErr(null); setField(undefined); setSnippet(null); setMatches([])
    return () => { generation.current++ }
  }, [open, side, initialName, initialL1])

  const ready = Boolean(selectedSide && choices.includes(selectedSide) &&
    (counterAccount || words.includes(l1)) && name.trim() && (!matches.length || note.trim()))

  const submit = () => {
    if (inFlight.current || !selectedSide || !ready) return
    const requestGeneration = generation.current
    const requestLedger = readContext()
    inFlight.current = true
    setBusy(true); setErr(null); setField(undefined); setSnippet(null); setMatches([])
    const details = { name: name.trim(), ...(note.trim() ? { note: note.trim() } : {}) }
    accountsApi.createAccount(selectedSide === 'counter'
      ? { ...details, side: 'counter', intent: 'create_distinct' }
      : { ...details, side: selectedSide, cn_l1: l1 })
      .then((r) => {
        if (generation.current !== requestGeneration || readContext() !== requestLedger) return
        if (!r.created) {
          if (r.mode === 'snippet') setSnippet({ text: r.snippet ?? '', why: r.reason })
          else setErr(uiText('没有新建往来对象，请返回选择已有对象。', 'No counterparty was created. Go back to select an existing one.'))
          return
        }
        toast.add({ type: 'success', timeout: TOAST_SHORT, title: uiText(`${subject}建好了`, `${subject} created`),
                    description: r.counter_label ?? r.cn_l2 })
        onCreated(r)
        onOpenChange(false)
      })
      .catch((e: ApiError) => {
        const b = (e.body ?? {}) as AccountBadRequest & { matches?: string[] }
         
        if (generation.current !== requestGeneration || readContext() !== requestLedger) return
        if (b.vocab) setCurrentVocab(b.vocab)
        setField(b.field)
        setMatches(b.matches ?? [])
        setErr(e.detail)
         
         
        toastUnexpectedFailure(e, `${subject}没建成`)
      })
      .finally(() => {
        if (generation.current !== requestGeneration) return
        inFlight.current = false
        setBusy(false)
      })
  }

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!busy) onOpenChange(v) }}>
      <DialogContent aria-describedby={undefined} className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-md" initialFocus={inputRef} finalFocus={returnFocus}>
        <DialogHeader>
          <DialogTitle>{counterAccount ? uiText('新建往来对象', 'New counterparty')
            : choices.length > 1 ? uiText('新建类别', 'New category')
            : selectedSide === 'exp' ? uiText('新建支出类别', 'New expense category')
            : selectedSide === 'inc' ? uiText('新建收入类别', 'New income category') : uiText('新建类别', 'New category')}</DialogTitle>
        </DialogHeader>

        { }
        <form {...enterSubmits(submit, !ready || busy || !!snippet)} className="contents"><TransactionForm className="min-h-0 overflow-y-auto scrollbar-thin" data-transaction-form-body>
          <div className="flex flex-col gap-3.5">
            {err && field !== 'name' && field !== 'note' && (counterAccount || field !== 'cn_l1') &&
              <div {...formErrorAttrs}><Banner tone="bad">{err}</Banner></div>}

            {snippet ? (
              <>
                <Banner tone="warn">
                  {uiText("这个", "This")}{subject}{uiText("还没建成，把下面这段贴进账本科目声明。", "has not been created. Paste the following into your account declarations.")}
                  {snippet.why ? `（${snippet.why}）` : ''}
                </Banner>
                <div>
                  <pre className="mt-1.5 overflow-x-auto rounded-input bg-bg-neutral px-3.5 py-2.5 text-min text-ink">
                    {snippet.text}
                  </pre>
                </div>
              </>
            ) : (
              <>
                <Field label={counterAccount ? uiText("姓名", "Name") : uiText("类别名", "Category name")}
                       error={field === 'name' ? err ?? undefined : undefined}>
                  <Input ref={inputRef} value={name} placeholder={counterAccount ? uiText("例如 张三", "e.g. Alex") : uiText("例如 宠物", "e.g. Pets")}
                         onChange={(e) => { setName(e.target.value); if (matches.length) { setMatches([]); setField(undefined); setErr(null) } }} />
                </Field>

                {choices.length > 1 && <div role="group" aria-label={uiText("类别方向", "Category type")} className="flex gap-2">
                  {choices.map((choice) => <Button key={choice} type="button" variant={selectedSide === choice ? 'secondary' : 'outline'}
                    aria-pressed={selectedSide === choice} onClick={() => {
                      if (selectedSide === choice) return
                      setSelectedSide(choice); setL1(''); setErr(null); setField(undefined)
                    }}>{choice === 'inc' ? uiText("收入类别", "Income category") : uiText("支出类别", "Expense category")}</Button>)}
                </div>}
                {!counterAccount && selectedSide && words.length === 0 && <p role="status" className="text-tiny text-ink-3">
                  {uiText("当前没有可新建的", "No eligible")}{selectedSide === 'inc' ? uiText("收入", "Income") : uiText("支出", "Expense")}{uiText("一级分类，请检查类别设置。", "categories. Check your settings.")}
                </p>}
                {!counterAccount && <Select items={words.map((w) => ({ value: w, label: w }))}
                        disabled={!selectedSide}
                        value={l1 || null}
                        onValueChange={(v) => setL1(typeof v === 'string' ? v : '')}>
                  <Field label={uiText("一级分类", "Parent category")} error={field === 'cn_l1' ? err ?? undefined : undefined}>
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder={uiText("挑一个一级分类", "Choose a parent category")} />
                    </SelectTrigger>
                  </Field>
                  <SelectContent>
                    {words.map((w) => <SelectItem key={w} value={w}>{w}</SelectItem>)}
                  </SelectContent>
                </Select>}

                <Field label={counterAccount ? uiText('区分信息', 'Distinguishing detail') : uiText('备注', 'Note')}
                       error={field === 'note' ? err ?? undefined : undefined}>
                  <Input value={note} placeholder={counterAccount ? uiText('例如 邻居', 'e.g. Neighbor') : uiText('这一类装的是什么', 'What belongs here?')}
                         onChange={(e) => { setNote(e.target.value); if (field === 'note') { setField(undefined); setErr(null) } }} />
                </Field>
                {matches.length > 0 && <div className="text-min">
                  <p className="m-0 text-ink-2">{uiText('已有同名对象', 'Existing counterparties with this name')}</p>
                  <ul className="m-0 list-none p-0">{matches.map(label => <li key={label}>{label}</li>)}</ul>
                </div>}
              </>
            )}
          </div>

        </TransactionForm>
          <DialogFooter>
            {snippet ? (
              <Button onClick={() => onOpenChange(false)}>{uiText("知道了", "Got it")}</Button>
            ) : (
              <>
                <Button type="button" variant="outline" disabled={busy}
                        onClick={() => onOpenChange(false)}>{counterAccount && field === 'note' ? uiText('返回选择', 'Back to selection') : uiText('再想想', 'Cancel')}</Button>
                <Button type="submit" disabled={!ready || busy} loading={busy}>
                  {counterAccount ? uiText('新建', 'Create') : uiText('建这个类别', 'Create category')}
                </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
