 
export function correctionTimestamp(value: string, timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone): string {
  const local = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?$/.exec(value)
  if (local) return local[1] + ' ' + local[2]
  if (!/T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(value)) return value
  const date = new Date(value)
  if (isNaN(date.getTime())) return value
  const parts = new Intl.DateTimeFormat('zh-CN', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZoneName: 'shortOffset' }).formatToParts(date)
  const part = (type: string) => parts.find(item => item.type === type)?.value ?? ''
  return part('year') + '-' + part('month') + '-' + part('day') + ' ' + part('hour') + ':' + part('minute') + ' ' + part('timeZoneName')
}
