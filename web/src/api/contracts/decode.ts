 
export type DecodeResult<T> = { ok: true; value: T } | { ok: false; issues: string[] }
type JsonRecord = Record<string, unknown>
const record = (value: unknown): value is JsonRecord => value !== null && typeof value === 'object' && !Array.isArray(value)
export const text = (value: unknown): value is string => typeof value === 'string'
export const token = (value: unknown): value is string => text(value) && value.trim().length > 0
export const nullableToken = (value: unknown): value is string | null => value === null || token(value)
export const decimal = (value: unknown): value is string => text(value) && value.trim() === value && /^[+-]?\d+(?:\.\d+)?$/.test(value)
 
export const share = (value: unknown): value is string | null => value === null || (text(value) && value.trim() === value && /^(?:\+?(?:0+(?:\.\d+)?|0*1(?:\.0+)?)|-0+(?:\.0+)?)$/.test(value))
export function fields(value: unknown, required: string[], optional: string[] = []): value is JsonRecord {
  return record(value) && required.every(k => Object.hasOwn(value, k)) && Object.keys(value).every(k => required.includes(k) || optional.includes(k))
}
export const taggedRevision = (value: unknown): value is string => token(value) && !/\s/.test(value) && /^[A-Za-z][A-Za-z0-9._-]*:\S+$/.test(value)
export const unique = (values: string[]) => new Set(values).size === values.length
export const fail = (field: string): DecodeResult<never> => ({ ok: false, issues: [field] })
