/**
 * 蜡烛仔前端扩展 —— 自包含模块, 删目录即整体卸载。
 *
 * `?mascot=1` 挂真桌宠三态, `?mascot=preview` 挂切换台; 默认不渲染,
 * P3 替换 44px 悬浮球后才改为常驻。删本目录即整体卸载, 不改动核心文件。
 */
import type { FrontendExtension } from '@/extensions/types'
import { MascotHost } from './MascotHost'

const extension: FrontendExtension = {
  id: 'mascot.pet',
  apiVersion: 1,
  slots: [
    {
      name: 'layout.navigation.extra',
      id: 'mascot-pet-host',
      order: 11,
      component: MascotHost,
    },
  ],
}

export default extension
