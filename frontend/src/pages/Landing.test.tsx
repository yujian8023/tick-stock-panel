// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', () => ({
  api: {
    authStatus: async () => ({ authenticated: false }),
  },
}))

let host: HTMLDivElement
let root: Root

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  // jsdom 没有 matchMedia / IntersectionObserver, 落地页的滚动动画会用到
  Object.assign(window, {
    matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
  })
  Object.assign(globalThis, {
    IntersectionObserver: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('落地页页脚展示数据源致谢', async () => {
  const { Landing } = await import('./Landing')
  await act(async () => {
    root.render(<MemoryRouter><Landing /></MemoryRouter>)
  })
  const text = host.textContent ?? ''
  expect(text).toContain('数据支持')
  expect(text).toContain('fuyao（扶摇）')
  expect(text).toContain('东方财富')
  expect(text).toContain('感谢以上数据源长期提供数据与接口支持')
  // 仍然保留合规声明
  expect(text).toContain('不构成投资建议')
})
