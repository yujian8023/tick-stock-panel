/**
 * 蜡烛仔前端扩展 —— 自包含模块, 删目录即整体卸载。
 *
 * P0 只注册常驻插槽并挂一个 `?mascot=1` 才出现的预览宿主;
 * P2/P3 会把预览替换为真正的桌宠三态(替换 44px 悬浮球), 不改动核心文件。
 */
import type { FrontendExtension } from '@/extensions/types'
import { MascotPreview } from './MascotPreview'

const extension: FrontendExtension = {
  id: 'mascot.pet',
  apiVersion: 1,
  slots: [
    {
      name: 'layout.navigation.extra',
      id: 'mascot-pet-host',
      order: 11,
      component: MascotPreview,
    },
  ],
}

export default extension
