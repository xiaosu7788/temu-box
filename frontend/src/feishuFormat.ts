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
