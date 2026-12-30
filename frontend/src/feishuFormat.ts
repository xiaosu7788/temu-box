const PRICE_COLUMN_PATTERN = /成本|价格|采购价|运费|费用|价差|单价|售价|报价|金额/
const NUMERIC_VALUE_PATTERN = /^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$/

export function formatFeishuField(column: string, value: string) {
  if (!PRICE_COLUMN_PATTERN.test(column)) return value
  const normalized = value.trim()
  if (!NUMERIC_VALUE_PATTERN.test(normalized)) return value
  const parsed = Number(normalized.replace(/,/g, ''))
  if (!Number.isFinite(parsed)) return value
  const formatted = parsed.toFixed(2)
  return formatted === '-0.00' ? '0.00' : formatted
}

export function primaryLink(value: string) {
  return value
    .split(/(?:,\s+|\n)/)
    .map((part) => part.trim())
    .find(Boolean) || ''
}

export function normalizeFeishuMediaUrl(value: string) {
  const first = primaryLink(value)
  if (!first) return ''
  if (first.startsWith('/api/feishu-media?')) return first
  try {
    const parsed = new URL(first)
    const match = parsed.pathname.match(/^\/open-apis\/drive\/v1\/medias\/([^/]+)\/download\/?$/i)
    if (!match) return ''
    const params = new URLSearchParams({ token: decodeURIComponent(match[1]) })
    const extra = parsed.searchParams.get('extra')
    if (extra) params.set('extra', extra)
    return `/api/feishu-media?${params.toString()}`
  } catch {
    return ''
  }
}

export function isLinkValue(value: string) {
  const first = primaryLink(value)
  return /^https?:\/\//i.test(first) || first.startsWith('/api/feishu-media?')
}

export function linkHref(value: string) {
  return normalizeFeishuMediaUrl(value) || primaryLink(value)
}

export function imagePreviewUrl(value: string) {
  const proxy = normalizeFeishuMediaUrl(value)
  if (proxy) return proxy
  const first = primaryLink(value)
  if (!first) return ''
  return /\.(png|jpe?g|gif|webp|bmp|avif)(\?|#|$)/i.test(first) ? first : ''
}
