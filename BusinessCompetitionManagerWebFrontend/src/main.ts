import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { ElLoading, ElMessage, provideGlobalConfig } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'

// Element Plus 按需样式：必须先于 global.scss 进入首屏 CSS，保证全局覆盖规则在后生效
import './plugins/element-plus-styles'
import App from './App.vue'
import router from './router'
import { setUnauthorizedHandler } from './api/client'
import { useAuthStore } from './stores/auth'
import { errorMessage } from './utils/errors'
import './assets/styles/global.scss'

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
app.use(router)
// Element Plus 按需引入：模板组件由 unplugin-vue-components 自动引入；
// 语言包（含 ElMessage/ElMessageBox 等命令式组件）与 v-loading 指令仍走官方全局入口
provideGlobalConfig({ locale: zhCn }, app, true)
app.use(ElLoading)

// 401 且 refresh 失败：清空会话并跳转登录页（中文提示原因，避免“突然跳走”）
setUnauthorizedHandler(() => {
  const auth = useAuthStore(pinia)
  const wasBooting = auth.booting
  const hadSession = Boolean(auth.accessToken)
  auth.clearSession()
  const current = router.currentRoute.value
  // 冷启动带着上次的过期 token 或从未登录过：都不弹“登录已过期”，只静默跳登录
  if (hadSession && !wasBooting) ElMessage.warning('登录已过期，请重新登录')
  if (current.name !== 'login') {
    void router.push({ name: 'login', query: { redirect: current.fullPath } })
  }
})

// 有 token 时恢复当前用户信息（并发去重：路由守卫也会 await 同一次会话补齐）
void useAuthStore(pinia).ensureSession()

// ---------- 全局异常兜底（中文提示 + 防刷屏） ----------
// 未捕获的渲染/生命周期/侦听器异常与 Promise 拒绝统一中文提示，原始错误进控制台；5 秒内只弹一次。
let lastGlobalErrorAt = 0
function showGlobalError(err: unknown, fallback: string): void {
  console.error('[全局异常]', err)
  const now = Date.now()
  if (now - lastGlobalErrorAt < 5000) return
  lastGlobalErrorAt = now
  ElMessage.error(errorMessage(err, fallback))
}

app.config.errorHandler = (err) => {
  showGlobalError(err, '页面渲染异常，请刷新后重试')
}
window.addEventListener('unhandledrejection', (e: PromiseRejectionEvent) => {
  showGlobalError(e.reason, '操作未完成，请刷新后重试')
})

app.mount('#app')
