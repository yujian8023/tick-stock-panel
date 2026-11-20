// 蜡烛仔 logo: 圆角方块身体 + 卷曲呆毛 + 一双眼睛 + 笑
//
// 概念:
//   - 圆角方块 = 一根被压扁的 K 线 / 一支蜡烛, 也是站点吉祥物「蜡烛仔」的正面
//   - 卷曲呆毛 = 蜡烛芯, 不做火苗: 我们不猜方向
//   - 眼神 + 微笑 = 拟人化, 让工具看起来像人
//
// 配色固定为品牌红 #D8392E + 近黑的眼 + 白色笑; 亮暗底都可读, 不再继承父级 color。
// 16px 实测：眼白高光在最小时仍成立 (见 brand-2026/mascot/README.md)。
interface LogoProps {
  className?: string
  size?: number
  style?: React.CSSProperties
}

export function Logo({ className, size = 32, style }: LogoProps) {
  return (
    <svg
      viewBox="0 0 32 32"
      width={size}
      height={size}
      fill="none"
      className={className}
      style={style}
      role="img"
      aria-label="蜡烛仔"
    >
      {/* 呆毛 / 蜡烛芯 */}
      <path
        d="M16 7.4c0-2.8 2.6-2.9 2.6-4.6"
        stroke="#D8392E"
        strokeWidth="1.7"
        strokeLinecap="round"
      />
      {/* 圆角方块身体 */}
      <rect x="6.3" y="7.1" width="19.4" height="21" rx="6" fill="#D8392E" />
      {/* 眼 */}
      <ellipse cx="12.4" cy="16.1" rx="2.3" ry="2.6" fill="#26090A" />
      <ellipse cx="19.6" cy="16.1" rx="2.3" ry="2.6" fill="#26090A" />
      {/* 眼白高光 */}
      <ellipse cx="13.1" cy="15.3" rx=".8" ry=".9" fill="#fff" />
      <ellipse cx="20.3" cy="15.3" rx=".8" ry=".9" fill="#fff" />
      {/* 笑 */}
      <path
        d="M13.5 20.3c.9 1.7 4.1 1.7 5 0"
        stroke="#fff"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
    </svg>
  )
}
