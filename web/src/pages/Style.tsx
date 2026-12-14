/* rounded-card */
















import { useState } from 'react'
import { ChevronDown, Download, Trash2 } from 'lucide-react'

import type { MonthStatus } from '../api/types'
import { Amount } from '../components/Amount'
import { FilterSelect } from '../components/layout/FilterSelect'
import { PeriodBar } from '../components/layout/PeriodBar'
import {
  Section, SectionBody, SectionHead, SECTION_GAP,
} from '../components/layout/Section'
import { Sidebar } from '../components/layout/Sidebar'
import {
  DEFAULT_PAGE_SIZE, PAGE_ALL, Pager, SERVER_PAGE_SIZES,
} from '../components/Pager'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import {
  Combobox, ComboboxCollection, ComboboxContent, ComboboxEmpty,
  ComboboxInput, ComboboxItem, ComboboxList,
} from '../components/ui/combobox'
import {
  Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter,
  DialogHeader, DialogTitle, DialogTrigger,
} from '../components/ui/dialog'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '../components/ui/dropdown-menu'
import { Input } from '../components/ui/input'
import {
  InputGroup, InputGroupAddon, InputGroupInput, InputGroupText,
} from '../components/ui/input-group'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '../components/ui/select'
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger,
} from '../components/ui/sheet'
import { Skeleton } from '../components/ui/skeleton'
import {
  Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow,
} from '../components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../components/ui/tabs'
import { toast } from '../lib/notifications'
import { TOAST_SHORT } from '../lib/toast'
import { Tooltip, TooltipContent, TooltipTrigger } from '../components/ui/tooltip'






const SWATCHES: { group: string; items: { cls: string; name: string; use: string }[] }[] = [
  {
    group: '① 基础：表面与墨色',
    items: [
      { cls: 'bg-bg border border-line', name: 'bg', use: '页面底色、区块底色' },
      { cls: 'bg-bg-neutral', name: 'bg-neutral', use: '浅灰填充：次按钮、输入槽、悬停底' },
      { cls: 'bg-bg-neutral-solid', name: 'bg-neutral-solid', use: '同一个灰的不透明版：骨架屏' },
      { cls: 'bg-ink', name: 'ink', use: '正文字色' },
      { cls: 'bg-ink-2', name: 'ink-2', use: '次一级字色：说明、分类标签的字' },
      { cls: 'bg-ink-3', name: 'ink-3', use: '最弱字色：表头文字、单位、脚注' },
      { cls: 'bg-line', name: 'line', use: '分隔线：表格行线、区块间发丝线' },
      { cls: 'bg-line-strong', name: 'line-strong', use: '加重一档：只用在表头下面那一条' },
    ],
  },
  {
    group: '② 品牌绿',
    items: [
      { cls: 'bg-forest', name: 'forest', use: '深绿：主按钮上的字、链接、强调文字' },
      { cls: 'bg-forest-hover', name: 'forest-hover', use: '深绿的悬停档' },
      { cls: 'bg-bright', name: 'bright', use: '亮绿：主按钮的底、聚焦圈、选中态' },
      { cls: 'bg-bright-hover', name: 'bright-hover', use: '亮绿的悬停档' },
      { cls: 'bg-bright-active', name: 'bright-active', use: '亮绿的按下档' },
    ],
  },
  {
    group: '③ 语义色：好消息 / 坏消息 / 提醒',
    items: [
      { cls: 'bg-pos', name: 'pos', use: '好消息的字：收入、增益、正数' },
      { cls: 'bg-pos-bg', name: 'pos-bg', use: '好消息的浅底：收入标签、成功横幅' },
      { cls: 'bg-neg', name: 'neg', use: '坏消息的字：亏损、负数、删除键的红' },
      { cls: 'bg-neg-hover', name: 'neg-hover', use: '实底红按钮的悬停档' },
      { cls: 'bg-neg-bg', name: 'neg-bg', use: '坏消息的浅底：错误横幅、删除键悬停底' },
      { cls: 'bg-warn', name: 'warn', use: '提醒的字' },
      { cls: 'bg-warn-accent', name: 'warn-accent', use: '提醒的强调：小圆点、角标' },
      { cls: 'bg-warn-bg', name: 'warn-bg', use: '提醒的浅底' },
    ],
  },
  {
    group: '④ 图表六色轮（按 1→6 顺序取用）',
    items: [
      { cls: 'bg-cat-1', name: 'cat-1', use: '绿（与品牌同族但亮得多）' },
      { cls: 'bg-cat-2', name: 'cat-2', use: '蓝' },
      { cls: 'bg-cat-3', name: 'cat-3', use: '青' },
      { cls: 'bg-cat-4', name: 'cat-4', use: '紫' },
      { cls: 'bg-cat-5', name: 'cat-5', use: '琥珀' },
      { cls: 'bg-cat-6', name: 'cat-6', use: '灰：专给「其他 / 未分类」' },
    ],
  },
  {
    group: '④′ 分类标签淡染底（由六色轮派生，改 cat-N 它就跟着变；已退役见下节）',
    items: [
      { cls: 'bg-chip-1 border border-line', name: 'chip-1', use: 'cat-1 掺 12% 白' },
      { cls: 'bg-chip-2 border border-line', name: 'chip-2', use: 'cat-2 掺 12% 白' },
      { cls: 'bg-chip-3 border border-line', name: 'chip-3', use: 'cat-3 掺 12% 白' },
      { cls: 'bg-chip-4 border border-line', name: 'chip-4', use: 'cat-4 掺 12% 白' },
      { cls: 'bg-chip-5 border border-line', name: 'chip-5', use: 'cat-5 掺 12% 白' },
      { cls: 'bg-chip-6 border border-line', name: 'chip-6', use: '灰：不进哈希池，只给「其他」' },
    ],
  },
  {
    group: '⑤ 渠道识别色（属数据不属主题，换皮肤也不要改）',
    items: [
      { cls: 'bg-logo-wechat', name: 'logo-wechat', use: '微信' },
      { cls: 'bg-logo-alipay', name: 'logo-alipay', use: '支付宝' },
      { cls: 'bg-logo-alipayhk', name: 'logo-alipayhk', use: '支付宝香港' },
      { cls: 'bg-logo-boc', name: 'logo-boc', use: '中国银行' },
      { cls: 'bg-logo-hsbc', name: 'logo-hsbc', use: '汇丰' },
      { cls: 'bg-logo-za', name: 'logo-za', use: '众安' },
      { cls: 'bg-logo-wise-bg', name: 'logo-wise-bg', use: 'Wise 的底' },
      { cls: 'bg-logo-wise-fg', name: 'logo-wise-fg', use: 'Wise 的字' },
      { cls: 'bg-logo-ibkr', name: 'logo-ibkr', use: '盈透证券' },
      { cls: 'bg-logo-kraken', name: 'logo-kraken', use: 'Kraken' },
      { cls: 'bg-logo-bank', name: 'logo-bank', use: '通用银行' },
      { cls: 'bg-logo-glyph border border-line', name: 'logo-glyph', use: '图标里那个白色图形' },
    ],
  },
]



const DEMO_CATS: { name: string; v: number; color: string; subs?: string[] }[] = [
  { name: '餐饮', v: 3200, color: 'var(--color-cat-1)', subs: ['外卖', '下馆子'] },
  { name: '交通', v: 2100, color: 'var(--color-cat-2)' },
  { name: '居住', v: 1750, color: 'var(--color-cat-3)', subs: ['水电'] },
  { name: '医疗', v: 980, color: 'var(--color-cat-4)' },
  { name: '学习', v: 640, color: 'var(--color-cat-5)' },
  { name: '其他', v: 260, color: 'var(--color-cat-6)' },
]

const SIZES: { cls: string; name: string; px: string }[] = [
  { cls: 'text-hero', name: 'hero', px: '46' },
  { cls: 'text-stat', name: 'stat', px: '23' },
  { cls: 'text-pool', name: 'pool', px: '20' },
  { cls: 'text-brand', name: 'brand', px: '17' },
  { cls: 'text-body', name: 'body', px: '15' },
  { cls: 'text-table', name: 'table', px: '14' },
  { cls: 'text-notes', name: 'notes', px: '13.5' },
  { cls: 'text-sm', name: 'sm', px: '13' },
  { cls: 'text-min', name: 'min', px: '12.5' },
  { cls: 'text-tag', name: 'tag', px: '12.5' },
  { cls: 'text-tiny', name: 'tiny', px: '12.5' },
]

const NF = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
})

const FRUIT = ['微信', '支付宝', '中国银行', '汇丰', 'Wise', '盈透证券']



function CatBar({ name, v, max, color, sub }: {
  name: string; v: number; max: number; color: string; sub?: boolean
}) {
  const paint = { background: color, opacity: sub ? 0.42 : 1 }
  return (
    <div className={`flex flex-wrap items-center gap-3 py-1 ${sub ? 'pl-5' : ''}`}>
      <span aria-hidden="true" style={paint}
            className="size-2.5 shrink-0 rounded-pill" />
      <span className={`w-20 shrink-0 truncate text-min ${
        sub ? 'text-ink-2' : 'text-ink'}`}>{name}</span>
      <span aria-hidden="true"
            className="h-1.5 flex-1 overflow-hidden rounded-pill bg-bg-neutral">
        <span className="block h-full"
              style={{ ...paint, width: `${(v / max * 100).toFixed(1)}%` }} />
      </span>
      <span className={`ml-auto w-20 shrink-0 text-right text-min tnum ${
        sub ? 'text-ink-2' : 'text-ink'}`}>{NF.format(v)}</span>
    </div>
  )
}




const CHIP_SKINS: Record<string, string> = {
  '1': 'bg-chip-1 text-chip-1-ink',
  '2': 'bg-chip-2 text-chip-2-ink',
  '3': 'bg-chip-3 text-chip-3-ink',
  '4': 'bg-chip-4 text-chip-4-ink',
  '5': 'bg-chip-5 text-chip-5-ink',
  '6': 'bg-chip-6 text-chip-6-ink',
  inc: 'bg-pos-bg text-pos',
  mut: 'bg-bg-neutral text-ink-2',
}

function Chip({ tone = 'mut', children }: {
  tone?: keyof typeof CHIP_SKINS; children: React.ReactNode
}) {
  return (
    <span className={`inline-flex shrink-0 rounded-pill px-2.5 py-0.5 text-tag ${
      CHIP_SKINS[tone] ?? CHIP_SKINS.mut}`}>
      {children}
    </span>
  )
}



const DEMO_MONTH = { month: '2026-07', state: 'closed' } as unknown as MonthStatus

export function StylePage() {
  const [tab, setTab] = useState('daily')
  const [demoPage, setDemoPage] = useState(1)
  const [demoSize, setDemoSize] = useState(DEFAULT_PAGE_SIZE)
  const [demoPeriod, setDemoPeriod] = useState({ from: '2026-07', to: '2026-07' })
  const [demoFilter, setDemoFilter] = useState('')

  return (
    <div className={`${SECTION_GAP} pb-8`}>
      <Section id="style-colors">
        {


}
        <SectionHead title="色表"
          note="改颜色只改 theme.css，全站跟着变，页面代码不用动。" />
        <SectionBody>
          <div className="flex flex-col gap-5">
            {SWATCHES.map((g) => (
              <div key={g.group}>
                <div className="mb-2 text-min text-ink-3">{g.group}</div>
                <div className="flex flex-wrap gap-3">
                  {g.items.map((s) => (
                    <div key={s.name} className="w-40">
                      <div className={`h-12 rounded-input ${s.cls}`} />
                      <div className="mt-1.5 text-min text-ink">{s.name}</div>
                      <div className="text-tiny text-ink-3">{s.use}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </SectionBody>
      </Section>

      <Section id="style-catbar">
        {


}
        <SectionHead title="分类条形图"
          note="六色轮按 1→6 顺序取用；子类目用父色降透明度。" />
        <SectionBody>
          <div className="max-w-lg">
            {DEMO_CATS.map((c) => (
              <div key={c.name}>
                <CatBar name={c.name} v={c.v} max={3200} color={c.color} />
                {(c.subs ?? []).map((s, i) => (
                  <CatBar key={s} name={s} v={c.v * (i ? 0.3 : 0.55)} max={3200}
                          color={c.color} sub />
                ))}
              </div>
            ))}
          </div>
        </SectionBody>
      </Section>

      <Section id="style-chips">
        {





}
        <SectionHead title="分类标签（已退役）"
          note="已退役：全站改用「圆点 + 灰字」条形图表示分类。" />
        <SectionBody>
          <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <Chip tone="1">餐饮</Chip>
              <Chip tone="2">交通</Chip>
              <Chip tone="3">居住</Chip>
              <Chip tone="4">医疗</Chip>
              <Chip tone="5">学习</Chip>
              <Chip tone="6">其他</Chip>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Chip tone="inc">工资</Chip>
              <Chip tone="mut">内部划转</Chip>
            </div>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-sizes">
        {
}
        <SectionHead title="字号阶梯"
          note="11 级到顶，其余字号不可用。" />
        <SectionBody>
          <div className="flex flex-col gap-1">
            {SIZES.map((s) => (
              <div key={s.name} className="flex flex-wrap items-baseline gap-x-4 gap-y-1 py-1.5">
                <span className="w-16 shrink-0 text-min text-ink-3">{s.name}</span>
                <span className="w-12 shrink-0 text-min text-ink-3 tnum">{s.px}</span>
                <span className={`${s.cls} min-w-0 basis-full break-words text-ink sm:basis-auto sm:flex-1`}>结账三步走 Ledger 1234</span>
              </div>
            ))}
          </div>
        </SectionBody>
      </Section>

      <Section id="style-weights">
        {

}
        <SectionHead title="字重"
          note="中文只用 400 / 700 两档字重。" />
        <SectionBody>
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-baseline gap-x-3">
              <span className="text-min text-ink-3">400 常规</span>
              <span className="text-body font-normal text-ink">正文和界面文字</span>
            </div>
            <div className="flex flex-wrap items-baseline gap-x-3">
              <span className="text-min text-ink-3">700 加粗</span>
              <span className="text-body font-bold text-ink">标题、表头和按钮</span>
            </div>
            <div className="flex flex-wrap items-baseline gap-x-3">
              <span className="text-min text-ink-3">650 表内金额</span>
              <span className="text-stat font-num text-ink tnum">12,345.67</span>
            </div>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-amount">
        {
}
        <SectionHead title="金额"
          note="等宽数字、货币码后缀，负数用会计式括号转红。" />
        <SectionBody>
          <div className="flex flex-col gap-4">
            <div>
              <div className="text-sm text-ink-3">净值</div>
              <div className="max-w-full overflow-x-auto scrollbar-thin text-hero font-normal leading-tight text-ink">
                <Amount value={1234567.89} ccy="CNY" tone="none" />
              </div>
            </div>
            <div className="flex flex-wrap gap-6">
              <div>
                <div className="text-sm text-ink-3">本月结余</div>
                <div className="text-stat"><Amount value={8420.5} ccy="CNY" tone="signed" /></div>
              </div>
              <div>
                <div className="text-sm text-ink-3">汇兑损益</div>
                <div className="text-stat"><Amount value={-1203.4} ccy="CNY" tone="signed" /></div>
              </div>
              <div>
                <div className="text-sm text-ink-3">欧元存款</div>
                <div className="text-stat"><Amount value={9876.54} ccy="EUR" tone="cash" /></div>
              </div>
              <div>
                <div className="text-sm text-ink-3">平衡检验</div>
                <div className="text-stat"><Amount value={0} ccy="CNY" /></div>
              </div>
            </div>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-buttons">
        {

}
        <SectionHead title="按钮"
          note="主按钮每屏限一个；破坏性动作分入口、确认两档红色。" />
        <SectionBody>
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center gap-3">
              <Button>入账并出报表</Button>
              <Button variant="secondary">上传账单</Button>
              <Button variant="outline">重新识别</Button>
              <Button variant="outline">跳过</Button>
              <Button variant="danger">删一笔</Button>
              <Button variant="danger-solid">确认删除</Button>
              <Button variant="link">查看附注</Button>
              <Button disabled>还不能结账</Button>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Button size="lg">大号</Button>
              <Button>标准</Button>
              <Button size="sm">小号</Button>
              <Button size="icon" aria-label="下载"><Download /></Button>
              <Button size="icon-sm" variant="secondary" aria-label="删除"><Trash2 /></Button>
            </div>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-badges">
        { }
        <SectionHead title="徽章" note="变体名对应后端徽章键，无需映射。" />
        <SectionBody>
          <div className="flex flex-wrap items-center gap-2">
            <Badge>本月</Badge>
            <Badge variant="ok">已结账</Badge>
            <Badge variant="bad">待确认</Badge>
            <Badge variant="warn">报表落后</Badge>
            <Badge variant="mut">未开始</Badge>
            <Badge variant="outline">手工月</Badge>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-inputs">
        {
}
        <SectionHead title="表单" note="聚焦环统一亮绿；表单控件一律白底，灰色不作常态底。" />
        <SectionBody>
          <div className="flex max-w-md flex-col gap-3">
            <Input placeholder="账本名字" />
            <Input placeholder="名字不能为空" aria-invalid />
            <InputGroup>
              <InputGroupInput placeholder="0.00" inputMode="decimal" />
              <InputGroupAddon align="inline-end">
                <InputGroupText>CNY</InputGroupText>
              </InputGroupAddon>
            </InputGroup>
            <Select defaultValue="直线法">
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="直线法">直线法</SelectItem>
                <SelectItem value="双倍余额递减法">双倍余额递减法</SelectItem>
              </SelectContent>
            </Select>
            <Combobox items={FRUIT}>
              <ComboboxInput placeholder="找一个来源" />
              <ComboboxContent>
                <ComboboxEmpty>没有匹配的来源</ComboboxEmpty>
                <ComboboxList>
                  <ComboboxCollection>
                    {(item: string) => (
                      <ComboboxItem key={item} value={item}>{item}</ComboboxItem>
                    )}
                  </ComboboxCollection>
                </ComboboxList>
              </ComboboxContent>
            </Combobox>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-tabs">
        <SectionHead title="分栏" note="tab 也是 chip，同样全胶囊。" />
        <SectionBody>
          <Tabs value={tab} onValueChange={(v) => setTab(String(v))}>
            <TabsList>
              <TabsTrigger value="daily">日常</TabsTrigger>
              <TabsTrigger value="pro">专业</TabsTrigger>
            </TabsList>
            <TabsContent value="daily" className="pt-3 text-sm text-ink-2">
              每个月都会走一遍的事。
            </TabsContent>
            <TabsContent value="pro" className="pt-3 text-sm text-ink-2">
              设定一次就很久不动的事。
            </TabsContent>
          </Tabs>
        </SectionBody>
      </Section>

      <Section id="style-table">
        {


}
        <SectionHead title="表格"
          note="直角发丝线、零竖线；文本左对齐，其余右对齐。" />
        <SectionBody>
          <Table scrollLabel="样式表格示例">
            <TableHeader>
              <TableRow>
                <TableHead className="text-left">科目</TableHead>
                <TableHead className="text-left">币种</TableHead>
                <TableHead>本期发生</TableHead>
                <TableHead>期末余额</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow>
                <TableCell className="text-left">活期存款</TableCell>
                <TableCell className="text-left">CNY</TableCell>
                <TableCell><Amount value={12400} ccy="" /></TableCell>
                <TableCell><Amount value={86420.11} ccy="" /></TableCell>
              </TableRow>
              <TableRow>
                <TableCell className="text-left">信用卡</TableCell>
                <TableCell className="text-left">CNY</TableCell>
                <TableCell><Amount value={-3280.4} ccy="" /></TableCell>
                <TableCell><Amount value={-7120.9} ccy="" /></TableCell>
              </TableRow>
              <TableRow>
                <TableCell className="text-left">欧元账户</TableCell>
                <TableCell className="text-left">EUR</TableCell>
                <TableCell><Amount value={0} ccy="" /></TableCell>
                <TableCell><Amount value={9876.54} ccy="" /></TableCell>
              </TableRow>
            </TableBody>
            <TableFooter>
              <TableRow>
                <TableCell className="text-left">合计</TableCell>
                <TableCell className="text-left">CNY</TableCell>
                <TableCell><Amount value={9119.6} ccy="" /></TableCell>
                <TableCell><Amount value={158374.42} ccy="" /></TableCell>
              </TableRow>
            </TableFooter>
          </Table>
        </SectionBody>
      </Section>

      <Section id="style-overlay">
        {


}
        <SectionHead title="浮层与提示"
          note="浮层类组件保留圆角与阴影，不受去卡片化影响。" />
        <SectionBody>
          <div className="flex flex-wrap items-center gap-3">
            <Dialog>
              <DialogTrigger render={<Button variant="secondary" />}>
                打开对话框
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>把这个月结掉？</DialogTitle>
                  <DialogDescription>
                    结账出三大表并归档一版，可随时回看。
                  </DialogDescription>
                </DialogHeader>
                <DialogFooter>
                  <DialogClose render={<Button variant="outline" />}>再想想</DialogClose>
                  <DialogClose render={<Button />}>结账</DialogClose>
                </DialogFooter>
              </DialogContent>
            </Dialog>

            <Sheet>
              <SheetTrigger render={<Button variant="secondary" />}>
                拉出侧栏
              </SheetTrigger>
              <SheetContent>
                <SheetHeader>
                  <SheetTitle>这一笔的来龙去脉</SheetTitle>
                  <SheetDescription>
                    出自哪份账单、命中了哪条规则、当时是谁确认的。
                  </SheetDescription>
                </SheetHeader>
              </SheetContent>
            </Sheet>

            <Button
              variant="secondary"
              onClick={() => toast.add({
                type: 'success',
                timeout: TOAST_SHORT,
                title: '已保存',
                description: '这条决定已经落盘，不用再点保存。',
              })}>
              弹一条提示
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger render={<Button variant="outline" />}>
                更多 <ChevronDown />
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuGroup>
                <DropdownMenuLabel>这个月</DropdownMenuLabel>
                <DropdownMenuItem>重新识别</DropdownMenuItem>
                <DropdownMenuItem>重出报表</DropdownMenuItem>
                </DropdownMenuGroup>
                <DropdownMenuSeparator />
                <DropdownMenuItem variant="destructive">清掉这个月</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>

            <Tooltip>
              <TooltipTrigger render={<Button variant="outline" />}>
                悬停看说明
              </TooltipTrigger>
              <TooltipContent>报表落后＝账变过了，报表还是旧的那一版。</TooltipContent>
            </Tooltip>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-pager">
        {



}
        <SectionHead title="翻页器"
          note="客户端清单可选「全部」，服务端分页上限 200。" />
        <SectionBody>
          <div className="flex flex-col gap-5">
            <div>
              <div className="mb-1.5 text-min text-ink-3">
                客户端清单（序时账、科目清单、账户清单……）：20 / 50 / 200 / 全部
              </div>
              <div className="rounded-input border border-line">
                <div className="px-4 py-6 text-center text-min text-ink-3">
                  这里是第 {demoPage} 页的 {demoSize === PAGE_ALL ? 407 : demoSize} 行
                </div>
                <Pager page={demoPage} size={demoSize} unit="row"
                       total={407}
                       pages={demoSize === PAGE_ALL ? 1 : Math.ceil(407 / demoSize)}
                       className="px-4 py-3"
                       onPage={setDemoPage}
                       onSize={(n) => { setDemoSize(n); setDemoPage(1) }} />
              </div>
            </div>
            <div>
              <div className="mb-1.5 text-min text-ink-3">
                服务端分页（收支流水）：20 / 50 / 200，
                <b className="font-bold">没有「全部」</b>
              </div>
              <div className="rounded-input border border-line">
                <Pager page={1} pages={9} total={175} size={20} unit="transaction"
                       sizes={SERVER_PAGE_SIZES}
                       className="px-4 py-3"
                       onPage={() => {}} onSize={() => {}} />
              </div>
            </div>
          </div>
        </SectionBody>
      </Section>

      <Section id="style-skeleton">
        { }
        <SectionHead title="骨架屏" note="读取中用不透明灰块占位，避免跳动。" />
        <SectionBody>
          <div className="flex max-w-md flex-col gap-2">
            <Skeleton className="h-6 w-40" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
          </div>
        </SectionBody>
      </Section>

      <Section id="style-sidebar">
        {




}
        <SectionHead title="侧栏与期间栏"
          note="侧栏管导航，期间栏管「看哪段时间」，全站统一交互。" />
        <SectionBody className="flex flex-col gap-6">
          {
}
          <div role="region" tabIndex={0} aria-label="导航样张横向滚动"
               className="min-w-0 max-w-full overflow-x-auto scrollbar-thin focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-bright"
               onClickCapture={(e) => { e.preventDefault(); e.stopPropagation() }}>
            <div className="flex w-max min-w-full flex-wrap items-start gap-6">
            <div className="w-56 pr-3">
              <div className="mb-2 text-min text-ink-3">展开（报表页，二级目录出来了）</div>
              <Sidebar page="statements" cur={DEMO_MONTH} collapsed={false}
                       onToggle={() => {}} />
            </div>
            <div>
              <div className="mb-2 text-min text-ink-3">收起</div>
              <div className="w-14 pr-1">
                <Sidebar page="overview" cur={DEMO_MONTH} collapsed
                         onToggle={() => {}} />
              </div>
            </div>
            </div>
          </div>

          <div className="flex flex-col gap-3">
            <PeriodBar {...demoPeriod} onRange={(from, to) => setDemoPeriod({ from, to })}/>
          </div>

          <div className="flex flex-col gap-3 pt-5">
            {

}
            <div className="text-min text-ink-3">
              区块标题行齐装：标题、meta、查看全部、工具位一次展示。
            </div>
            <SectionHead
              title="支出分类"
              meta={<span className="inline-flex flex-wrap gap-x-2"><span>2026-07</span><span>进行中</span></span>}
              more={{ label: '查看全部', href: '#', onClick: () => {} }}>
              <FilterSelect value={demoFilter} onChange={setDemoFilter}
                            placeholder="全部账户"
                            items={FRUIT.map((f) => ({ value: f, label: f }))} />
            </SectionHead>
          </div>
        </SectionBody>
      </Section>
    </div>
  )
}
