/**
 * 6 位 A 股代码 → 带交易所后缀（与后端 `convertible_bond_lifecycle._symbol` 口径一致）。
 *
 * 用途：列表页拿到的常常是裸 6 位代码（转债/打新/榜单接口），而 `StockPreviewDialog`、
 * `listNav` 的 navList、个股分析跳转都必须用 `600000.SH` 这种带后缀形态。
 * 映射规则：60/68/90/11/51/58 → SH；00/30/20/12/15 → SZ；8/4/92 → BJ；其余兜底 SH。
 */
export function withExchange(code: string | null | undefined): string {
  const c = (code || '').trim().toUpperCase()
  if (!c) return ''
  if (c.includes('.')) return c
  if (/^(60|68|90|11|51|58)/.test(c)) return `${c}.SH`
  if (/^(00|30|20|12|15)/.test(c)) return `${c}.SZ`
  if (/^(8|4|92)/.test(c)) return `${c}.BJ`
  return `${c}.SH`
}
