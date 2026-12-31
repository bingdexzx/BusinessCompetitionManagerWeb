/** UI 回归使用独立 Vite 端口、模拟数据和临时浏览器，不访问比赛服务。 */
import { createServer } from 'vite'
import { chromium } from '@playwright/test'
import assert from 'node:assert/strict'
import { mkdir, readFile, readdir } from 'node:fs/promises'

for (const file of await readdir('src/views', { recursive: true })) {
  if (!file.endsWith('.vue')) continue
  const source = await readFile('src/views/' + file, 'utf8')
  assert.doesNotMatch(source, /<el-pagination\b/, file + ' 请使用 TablePager')
  assert.doesNotMatch(source, /<el-dialog\b[^>]*\swidth="\d+px"/, file + ' 请使用统一弹窗宽度')
}

for (const file of await readdir('src', { recursive: true })) {
  if (!/\.(vue|ts)$/.test(file) || /(?:^|[\\/])feedback\.ts$/.test(file)) continue
  const source = await readFile('src/' + file, 'utf8')
  assert.doesNotMatch(source, /\bElMessage(?:Box)?\s*\./, file + ' 请使用公共消息与弹窗')
}

const entry = '/ui-check.js'
const server = await createServer({
  server: { host: '127.0.0.1', port: 0, hmr: false, open: false },
  plugins: [{
    name: 'ui-check',
    resolveId(id) { if (id === entry) return id },
    load(id) {
      if (id !== entry) return
      return `
        import { createApp } from 'vue'
        import { createPinia } from 'pinia'
        import { createRouter, createMemoryHistory } from 'vue-router'
        import { ElLoading, provideGlobalConfig } from 'element-plus'
        import zhCN from 'element-plus/es/locale/lang/zh-cn'
        import '/src/plugins/element-plus-styles'
        import '/src/assets/styles/global.scss'
        import { useAuthStore } from '/src/stores/auth'
        const views = {'FirmManage':()=>import('/src/views/FirmManageView.vue'),'Contracts':()=>import('/src/views/ContractsView.vue'),'UserManagement':()=>import('/src/views/UserManagementView.vue'),'StockMarket':()=>import('/src/views/StockMarketView.vue')}
        const name = location.search.slice(1)
        const { default: View } = await views[name]()
        const app = createApp(View, { cid: '1' })
        app.use(createPinia())
        app.use(createRouter({history:createMemoryHistory(), routes:[]}))
        app.use(ElLoading)
        provideGlobalConfig({locale:zhCN},app,true)
        useAuthStore().user = { id: 1, isSuperuser:true, memberships:[] }
        app.mount('#app')
      `
    },
  }],
})
let browser
try {
  await server.listen()
  const base = server.resolvedUrls.local[0]
  browser = await chromium.launch(process.env.UI_BROWSER ? {channel: process.env.UI_BROWSER} : {})
  const page = await browser.newPage({reducedMotion:'reduce'})
  const errors = []
  await page.routeWebSocket('**/*', () => {})
  page.on('pageerror', e => { errors.push(e.message); console.error(e.message) })
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== new URL(base).origin) return route.abort()
    if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:
      '<meta charset="utf-8"><main class="app-content" style="padding:var(--content-padding)" id="app"></main><script type="module" src="/ui-check.js"></script>'})
    if (!url.pathname.startsWith('/api/')) return route.continue()
    const row = {id:1,username:'demo',name:'青山商社采购合同',status:'POSTED',isActive:true,roundNo:1,
      contractTypeKey:'采购',unifiedNumber:'DEMO-FY1-00001',fiscalYear:1,createdAt:'2026-12-01T08:00:00Z',
      parties:[{role:'买方',companyName:'青山商社'}]}
    const json = /\/(users|contracts)$/.test(url.pathname)
      ? {items:[row],total:150,page:Number(url.searchParams.get('page')||1)}
      : url.pathname.endsWith('/stock/sync')
      ? {stocks:[{id:1,code:'A01',name:'青山商社',currentPrice:123,changePct:2,round:1}],round:1,mode:'snapshot'}
      : []
    return route.fulfill({json})
  })
  await mkdir('test-results/ui', { recursive:true })
  for (const view of ['Contracts','UserManagement','StockMarket']) {
    await page.goto(base+'?'+view)
    for (const width of [1366,768,390,320]) {
      await page.setViewportSize({width,height:850})
      await page.locator(width <= 640 ? '.mc-card' : '.el-table__row').first().waitFor({timeout:15000}).catch(async e=>{ console.log((await page.locator('body').innerText()).slice(0,300)); throw e })
      await page.evaluate(()=>document.fonts.ready)
      const overflow = await page.evaluate(()=>document.documentElement.scrollWidth - innerWidth)
      await page.screenshot({path:'test-results/ui/'+view+'-'+width+'.png'})
      assert.equal(overflow,0,view+' '+width+' 溢出 '+overflow)
      assert.equal(await page.locator('h1.page-title').count(),1)
      if (view==='Contracts' && width===320) {
        await page.locator('.table-pager .btn-prev').click()
        await page.getByText('1 / 3', {exact:true}).waitFor({timeout:5000})
      }
      if (view==='Contracts' && width===1366) {
        await Promise.all([page.waitForRequest(r=>r.url().includes('/contracts?') && r.url().includes('page=2')),
          page.locator('.table-pager .btn-next').click()])
      }
    }
    console.log(view,'OK')
  }
  await page.goto(base+'?FirmManage')
  page.setDefaultTimeout(6000)
  await page.getByText('新建商社', {exact:true}).first().click()
  const modal = page.locator('.el-dialog')
  await modal.getByText('保存', {exact:true}).click()
  const error = modal.locator('.el-form-item__error')
  await error.waitFor()
  assert.equal(await error.innerText(), '请输入商社名称')
  assert.equal(await page.locator('.el-message').count(), 0)
  await modal.locator('input').first().fill('测试商社')
  await error.waitFor({state:'hidden'})
  await modal.getByText('取消', {exact:true}).click()
  await page.evaluate(async () => {
    const { notify, dialogs } = await import('/src/utils/feedback.ts')
    notify.error(new Error('Failed to fetch'))
    notify.error(new Error('Failed to fetch'))
    void dialogs.danger('确认删除测试记录？', '删除记录').catch(() => {})
  })
  const toast = page.locator('.el-message--error')
  await toast.first().waitFor()
  assert.equal(await toast.count(), 1)
  assert.match(await toast.innerText(), /网络连接失败/)
  const danger = page.locator('.el-message-box .confirm-danger')
  await danger.waitFor()
  assert.equal(await danger.innerText(), '删除')
  assert.equal(await danger.evaluate(el=>getComputedStyle(el).backgroundColor), 'rgb(185, 28, 28)')
  await page.locator('.el-message-box').getByText('取消', {exact:true}).click()
  console.log('Form and feedback OK')
  assert.deepEqual(errors,[])
} finally {
  await browser?.close()
  await server.close()
}
