// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { DataQualityDayPublic } from '@/lib/api'

const mock = vi.hoisted(() => ({ admin: true as boolean | undefined, calls: 0 }))

vi.mock('@/lib/useSharedQueries', () => ({
  useIsAdmin: () => mock.admin,
}))

vi.mock('@/lib/api', () => ({
  api: {
    dataQualityDay: async (): Promise<DataQualityDayPublic> => {
      mock.calls += 1
      return {
        date: '2026-12-03',
        exists: true,
        overall: 'partial',
        stale: false,
        datasets: [{
          key: 'stock_daily', label: '股票日K', status: 'partial', missing_count: 5, note: '',
        }],
        note: '',
      }
    },
  },
}))

import { AdminCoverageNotice } from './AdminCoverageNotice'

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  mock.admin = true
  mock.calls = 0
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

async function render(ui: React.ReactNode) {
  await act(async () => {
    root.render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
  })
  await act(async () => { await Promise.resolve() })
}

const text = () => host.textContent ?? ''

it('非管理员不请求台账也不渲染', async () => {
  mock.admin = false
  await render(<AdminCoverageNotice keys={['stock_daily']} hint="x" />)
  expect(text()).toBe('')
  expect(mock.calls).toBe(0)
})

it('管理员鉴权未完成时不请求', async () => {
  mock.admin = undefined
  await render(<AdminCoverageNotice keys={['stock_daily']} hint="x" />)
  expect(mock.calls).toBe(0)
})

it('管理员在缺口日看到本页相关提示', async () => {
  await render(<AdminCoverageNotice keys={['stock_daily']} hint="命中数会偏少" day="2026-12-03" />)
  expect(mock.calls).toBeGreaterThan(0)
  expect(text()).toContain('当日数据覆盖不完整')
  expect(text()).toContain('股票日K缺5')
  expect(text()).toContain('命中数会偏少')
})
