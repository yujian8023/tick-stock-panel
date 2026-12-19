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

/**
 * 是否 A 股个股（用于「股权关联」入口显隐）。
 *
 * 个股与指数/ETF/转债代码空间重叠（`000001.SH` 是上证指数、`000001.SZ` 是平安银行），
 * 因此按「交易所 + 代码段」双重判断：沪市 60/68/90、深市 00/30、北交所 8/4/92。
 * 指数（000/399/899 段）、ETF（51/58/15/12）、转债（11/12）都会被排除。
 */
export function isStockSymbol(symbol: string | null | undefined): boolean {
  const [code, ex] = (symbol || '').trim().toUpperCase().split('.')
  if (!/^\d{6}$/.test(code || '') || !ex) return false
  if (ex === 'SH') return /^(60|68|90)/.test(code)
  if (ex === 'SZ') return /^(00|30)/.test(code)
  if (ex === 'BJ') return /^(8|4|92)/.test(code)
  return false
}
