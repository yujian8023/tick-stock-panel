// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { CoverageNotice } from './CoverageNotice'
import type { DataQualityDayPublic } from '@/lib/api'

type Dataset = DataQualityDayPublic['datasets'][number]

function day(overall: DataQualityDayPublic['overall'], datasets: Dataset[]): DataQualityDayPublic {
  return { date: '2026-12-03', exists: true, overall, stale: false, datasets, note: '' }
}

const ds = (key: string, label: string, status: Dataset['status'], missing_count = 0): Dataset =>
  ({ key, label, status, missing_count, note: '' })

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

const text = () => host.textContent ?? ''

it('无台账或无缺口时不渲染', () => {
  act(() => root.render(<CoverageNotice quality={undefined} hint="x" />))
  expect(text()).toBe('')
  act(() => root.render(
    <CoverageNotice quality={day('ok', [ds('index_daily', '指数日K', 'ok')])} hint="x" />,
  ))
  expect(text()).toBe('')
})

it('只关心页面自身数据集, 别的数据集缺口不误报', () => {
  act(() => root.render(
    <CoverageNotice
      quality={day('partial', [ds('stock_daily', '股票日K', 'partial', 5)])}
      keys={['index_daily', 'index_enriched']}
      hint="x"
    />,
  ))
  expect(text()).toBe('')
})

it('相关数据集 partial 时展示缺口与提示', () => {
  act(() => root.render(
    <CoverageNotice
      quality={day('partial', [
        ds('stock_daily', '股票日K', 'partial', 5),
        ds('index_daily', '指数日K', 'partial', 3),
      ])}
      keys={['index_daily']}
      hint="空值不代表当日无行情"
    />,
  ))
  expect(text()).toContain('当日数据覆盖不完整')
  expect(text()).toContain('指数日K缺3')
  expect(text()).not.toContain('股票日K')
  expect(text()).toContain('空值不代表当日无行情')
})

it('相关数据集 failed 时标题为抓取失败', () => {
  act(() => root.render(
    <CoverageNotice
      quality={day('failed', [ds('index_daily', '指数日K', 'failed', 0)])}
      keys={['index_daily']}
      hint="x"
    />,
  ))
  expect(text()).toContain('当日数据抓取失败')
})
