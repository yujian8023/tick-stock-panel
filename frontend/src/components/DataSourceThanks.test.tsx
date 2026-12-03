// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { DATA_SOURCES, DataSourceThanks } from './DataSourceThanks'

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

it('看板版列出全部数据源并致谢', () => {
  act(() => root.render(<DataSourceThanks variant="app" />))
  for (const s of DATA_SOURCES) expect(text()).toContain(s)
  expect(text()).toContain('数据支持')
  expect(text()).toContain('谨致感谢')
  expect(host.querySelector('a')).toBeNull()
})

it('落地页版给出感谢语且不挂外链', () => {
  act(() => root.render(<DataSourceThanks variant="landing" />))
  expect(text()).toContain('数据支持')
  for (const s of DATA_SOURCES) expect(text()).toContain(s)
  expect(text()).toContain('感谢以上数据源长期提供数据与接口支持')
  expect(host.querySelector('a')).toBeNull()
})
