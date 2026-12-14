import { fields, token, text, nullableToken, decimal, share, unique, fail, type DecodeResult } from './decode'

export const CHART_SCHEMA = 'ledger.chart.semantic.v1'

export type SemanticToken = 'income'|'expense'|'asset'|'liability'|'equity'|'transfer'|'positive'|'negative'|'neutral'|'accent'
export interface ChartReading { id:string; label:string; amount:{exact:string;display:string;unit:string|null}; share:string|null; sign:'positive'|'negative'|'zero'|'neutral'; token:SemanticToken }
interface ChartScope { ledger:string; period:string|null; as_of:string|null; archive:string|null; policy_revision:string|null }
interface ChartBase { schema:typeof CHART_SCHEMA; scope:ChartScope; revision:string }
export type ChartData = {
  trend:{series:{id:string;label:string}[];points:{id:string;label:string;values:{series_id:string;reading:ChartReading|null}[]}[]}
  exposure:{items:ChartReading[]}
  flow:{nodes:(ChartReading&{side:'left'|'center'|'right'})[];links:(ChartReading&{from:string;to:string})[]}
  returns:{points:{id:string;label:string;portfolio:ChartReading|null;benchmark:ChartReading|null}[];basis:string}
}
export type SemanticChart = { [K in keyof ChartData]: ChartBase & {kind:K} & (
  {availability:{state:'ready';reason:string|null};data:ChartData[K]} | {availability:{state:'unavailable';reason:string};data:null}) }[keyof ChartData]
const TOKENS = new Set(['income','expense','asset','liability','equity','transfer','positive','negative','neutral','accent'])
const READING = ['id','label','amount','share','sign','token']
function reading(value:unknown, extras:string[]=[]): ChartReading | null {
  if (!fields(value, [...READING,...extras]) || !token(value.id) || !text(value.label) || !fields(value.amount,['exact','display','unit']) || !decimal(value.amount.exact) || !text(value.amount.display)
    || !(value.amount.unit === null || text(value.amount.unit)) || !share(value.share) || !['positive','negative','zero','neutral'].includes(value.sign as string)
    || !token(value.token) || /[#();]/.test(value.token)) return null
  return {id:value.id,label:value.label,amount:{exact:value.amount.exact,display:value.amount.display,unit:value.amount.unit},share:value.share,sign:value.sign as ChartReading['sign'],token:TOKENS.has(value.token)?value.token as SemanticToken:'neutral'}
}
export function decodeSemanticChart(value:unknown):DecodeResult<SemanticChart> {
  if (!fields(value,['schema','kind','scope','revision','availability','data']) || value.schema !== CHART_SCHEMA || !['trend','exposure','flow','returns'].includes(value.kind as string)
    || !fields(value.scope,['ledger','period','as_of','archive','policy_revision']) || !token(value.scope.ledger) || ![value.scope.period,value.scope.as_of,value.scope.archive,value.scope.policy_revision].every(nullableToken)
    || !token(value.revision) || !fields(value.availability,['state','reason']) || !(value.availability.reason === null || text(value.availability.reason))) return fail('chart')
  if (value.availability.state === 'unavailable') return token(value.availability.reason) && value.data === null ? {ok:true,value:structuredClone(value) as unknown as SemanticChart}:fail('chart.unavailable')
  if (value.availability.state !== 'ready') return fail('chart.availability')
  const data=value.data, clone=structuredClone(value)
  if (value.kind === 'trend') {
    if (!fields(data,['series','points']) || !Array.isArray(data.series) || !Array.isArray(data.points)) return fail('chart.trend')
    const series: {id:string;label:string}[]=[]
    for(const s of data.series){if(!fields(s,['id','label']) || !token(s.id) || !text(s.label))return fail('chart.trend.series');series.push({id:s.id,label:s.label})}
    if(!unique(series.map(s=>s.id)))return fail('chart.trend.series_id')
    const ids=new Set(series.map(s=>s.id)),points=[]
    for (const p of data.points) {
      if (!fields(p,['id','label','values']) || !token(p.id) || !text(p.label) || !Array.isArray(p.values) || p.values.length!==series.length) return fail('chart.trend.points')
      const bySeries=new Map<string,{series_id:string;reading:ChartReading|null}>()
      for(const v of p.values){
        if(!fields(v,['series_id','reading']) || !token(v.series_id) || !ids.has(v.series_id) || bySeries.has(v.series_id))return fail('chart.trend.values')
        const r=v.reading===null?null:reading(v.reading)
        if(r===null && v.reading!==null || r!==null && r.id!==v.series_id)return fail('chart.trend.reading')
        bySeries.set(v.series_id,{series_id:v.series_id,reading:r})
      }
       
      points.push({id:p.id,label:p.label,values:series.map(s=>bySeries.get(s.id)!)})
    }
    if (!unique(points.map(p=>p.id))) return fail('chart.trend.id')
    clone.data={series,points}
  } else if (value.kind === 'exposure') {
    if (!fields(data,['items']) || !Array.isArray(data.items)) return fail('chart.exposure')
    const items=data.items.map(v=>reading(v))
    if (items.some(v=>v === null) || !unique(items.map(v=>v!.id))) return fail('chart.exposure.items')
    clone.data={items}
  } else if (value.kind === 'flow') {
    if (!fields(data,['nodes','links']) || !Array.isArray(data.nodes) || !Array.isArray(data.links)) return fail('chart.flow')
    const nodes=[]
    for (const n of data.nodes) { const r=reading(n,['side']); if (!r || !fields(n,[...READING,'side']) || !['left','center','right'].includes(n.side as string)) return fail('chart.flow.nodes');nodes.push({...r,side:n.side}) }
    const sides=new Map(nodes.map(n=>[n.id,n.side]));if(sides.size!==nodes.length)return fail('chart.flow.node_id')
    const centers=nodes.filter(n=>n.side==='center')
    if(centers.length>1)return fail('chart.flow.center')
    const links=[]
    for (const l of data.links) { const r=reading(l,['from','to']); if(!r || !fields(l,[...READING,'from','to']) || !token(l.from) || !token(l.to) || !sides.has(l.from) || !sides.has(l.to))return fail('chart.flow.links');links.push({...r,from:l.from,to:l.to}) }
    if(!unique(links.map(l=>l.id)))return fail('chart.flow.link_id')
    if(centers.length && links.some(l=>{
      const from=sides.get(l.from),to=sides.get(l.to)
      return !(from==='left' && to==='center' || from==='center' && to==='right')
    }))return fail('chart.flow.center_link')
    clone.data={nodes,links}
  } else {
    if(!fields(data,['points','basis']) || !token(data.basis) || !Array.isArray(data.points))return fail('chart.returns')
    const points=[]
    for(const p of data.points){
      if(!fields(p,['id','label','portfolio','benchmark']) || !token(p.id) || !text(p.label))return fail('chart.returns.points')
      const portfolio=p.portfolio === null?null:reading(p.portfolio),benchmark=p.benchmark === null?null:reading(p.benchmark)
      if(portfolio === null && p.portfolio !== null || benchmark === null && p.benchmark !== null)return fail('chart.returns.values')
      points.push({id:p.id,label:p.label,portfolio,benchmark})
    }
    if(!unique(points.map(p=>p.id)))return fail('chart.returns.id')
    clone.data={points,basis:data.basis}
  }
  return {ok:true,value:clone as unknown as SemanticChart}
}
