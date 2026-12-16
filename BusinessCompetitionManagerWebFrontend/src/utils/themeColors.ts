// variables.scss 令牌的 JS 镜像：canvas/ECharts/Konva 无法使用 CSS var()，
// 图形层颜色统一从这里取值；令牌改动时两处同步。
export const UI_COLORS = {
  primary: "#4f46e5",
  textPrimary: "#1a1d29",
  textSecondary: "#6b7280",
  textRegular: "#374151",
  textTertiary: "#9ca3af",
  success: "#16a34a",
  warning: "#f59e0b",
  danger: "#ef4444",
} as const
