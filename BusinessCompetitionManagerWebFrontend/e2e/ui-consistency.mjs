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
        const views = {'Maps':()=>import('/src/views/data-management/MapsManager.vue'),'FirmManage':()=>import('/src/views/FirmManageView.vue'),'Contracts':()=>import('/src/views/ContractsView.vue'),'UserManagement':()=>import('/src/views/UserManagementView.vue'),'StockMarket':()=>import('/src/views/StockMarketView.vue')}
        const name = location.search.slice(1)
        const { default: View } = await views[name]()
        const app = createApp(View, { cid: '1' })
        app.use(createPinia())
        app.use(createRouter({history:createMemoryHistory(), routes:[]}))
        app.use(ElLoading)
        provideGlobalConfig({locale:zhCN},app,true)
        useAuthStore().user = { id: 1, isSuperuser:true, memberships:[] }
        const { observeTouchViewport } = await import('/src/utils/touchViewport.ts')
        observeTouchViewport()
        app.mount('#app')
        if (name === 'Maps') window.stages = (await import('konva')).default.stages
      `
    },
  }],
})
let browser
try {
  await server.listen()
  const base = server.resolvedUrls.local[0]
  browser = await chromium.launch(process.env.UI_BROWSER ? {channel: process.env.UI_BROWSER} : {})
  const touch = process.argv.includes('--touch') || process.env.UI_TOUCH === '1'
  const page = await browser.newPage({reducedMotion:'reduce',hasTouch:touch,isMobile:touch})
  const press = touch ? 'tap' : 'click'
  const errors = []
  await page.routeWebSocket('**/*', () => {})
  page.on('pageerror', e => { errors.push(e.message); console.error(e.message) })
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== new URL(base).origin) return route.abort()
    if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:
      '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><main class="app-content" style="padding:var(--content-padding)" id="app"></main><script type="module" src="/ui-check.js"></script>'})
    if (!url.pathname.startsWith('/api/')) return route.continue()
    const row = {id:1,username:'demo',name:'青山商社采购合同',status:'POSTED',isActive:true,roundNo:1,
      contractTypeKey:'采购',unifiedNumber:'DEMO-FY1-00001',fiscalYear:1,createdAt:'2026-12-01T08:00:00Z',
      parties:[{role:'买方',companyName:'青山商社'}]}
    if (url.pathname.endsWith('/candles')) return route.fulfill({ json: Array.from({length:32},
      (_,i)=>({round:i+1,open:120,close:122,high:124,low:119,volume:100})) })
    if (url.pathname.endsWith('/map_nodes')) return route.fulfill({
      json:{items:[{id:1,name:'测试节点',x:100,y:160}],total:1}
    })
    if (url.pathname.includes('/map') || url.pathname.includes('/basedata/')) return route.fulfill({json:{items:[],total:0}})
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
      if (touch && width <= 640) {
        const small = await page.locator('.page-actions button,.mc-actions button,.table-pager button,.el-input__wrapper').evaluateAll(
          els=>els.filter(el=>el.offsetWidth && (el.offsetWidth<44 || el.offsetHeight<44)).map(el=>el.outerHTML.slice(0,120)))
        assert.deepEqual(small,[],view+' touch targets '+width)
      }
      const overflow = await page.evaluate(()=>document.documentElement.scrollWidth - innerWidth)
      await page.screenshot({path:'test-results/ui/'+view+'-'+width+'.png'})
      assert.equal(overflow,0,view+' '+width+' 溢出 '+overflow)
      assert.equal(await page.locator('h1.page-title').count(),1)
      if (view==='Contracts' && width===320) {
        await page.locator('.table-pager .btn-prev')[press]()
        await page.getByText('1 / 3', {exact:true}).waitFor({timeout:5000})
      }
      if (view==='Contracts' && width===1366) {
        await Promise.all([page.waitForRequest(r=>r.url().includes('/contracts?') && r.url().includes('page=2')),
          page.locator('.table-pager .btn-next')[press]()])
      }
    }
    if (touch && view === 'StockMarket') {
      const advance = page.getByText('推进轮次',{exact:true})
      await advance.evaluate(el=>{el.click();el.click()})
      await page.locator('.el-message-box').first().waitFor()
      assert.equal(await page.locator('.el-message-box:visible').count(),1)
      await page.locator('.el-message-box').getByText('取消',{exact:true}).tap()
      await page.getByText('查看行情',{exact:true}).first().tap()
      await page.locator('.kline-chart canvas').first().waitFor({timeout:6000})
      for (const label of ['放大','缩小']) await page.getByText(label,{exact:true}).tap()
    }
    console.log(view,'OK')
  }
  if (touch) {
    await page.setViewportSize({width:390,height:844})
    await page.goto(base+'?Maps')
    await page.waitForFunction(()=>window.stages?.[0]?.width()>0,null,{timeout:10000})
    const client = await page.context().newCDPSession(page)
    const send = (type,xs)=>client.send('Input.dispatchTouchEvent',{type,touchPoints:xs.map((x,id)=>({x,y:390,id}))})
    const pose = ()=>page.evaluate(()=>[window.stages[0].x(),window.stages[0].scaleX()])
    await page.locator('.mm-canvas-wrapper canvas').first().waitFor({timeout:5000})
    await page.evaluate(()=>document.fonts.ready)
    const initial = await pose()
    await send('touchStart',[145])
    await send('touchMove',[190])
    await send('touchEnd',[])
    assert.notEqual((await pose())[0],initial[0],'地图平移')
    await send('touchStart',[130,220])
    await send('touchMove',[100,250])
    await send('touchEnd',[])
    assert.ok((await pose())[1]>initial[1],'地图双指缩放')
    const nodePos = ()=>page.evaluate(()=>{
      const stage=window.stages[0]
      const point=stage.findOne('#node-1').getAbsolutePosition()
      const rect=stage.container().getBoundingClientRect()
      return {x:point.x+rect.left,y:point.y+rect.top,offset:point.x-stage.width()/2}
    })
    await page.waitForFunction(()=>!window.stages[0].container().style.transform)
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
    const point = await nodePos()
    await client.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:point.x,y:point.y}]})
    await page.waitForTimeout(620)
    await send('touchEnd',[])
    assert.ok(Math.abs((await nodePos()).offset)<1,'长按节点后居中')
    console.log('Map gestures OK')
  }
  await page.goto(base+'?FirmManage')
  page.setDefaultTimeout(6000)
  await page.getByText('新建商社', {exact:true}).first()[press]()
  const modal = page.locator('.el-dialog')
  await modal.getByText('保存', {exact:true})[press]()
  if (touch) {
    await page.setViewportSize({width:320,height:360})
    await modal.locator('input').first().tap()
    assert.ok(await modal.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight))
    await page.setViewportSize({width:320,height:850})
  }
  const error = modal.locator('.el-form-item__error')
  await error.waitFor()
  assert.equal(await error.innerText(), '请输入商社名称')
  assert.equal(await page.locator('.el-message').count(), 0)
  await modal.locator('input').first().fill('测试商社')
  await error.waitFor({state:'hidden'})
  await modal.getByText('取消', {exact:true})[press]()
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
  await page.locator('.el-message-box').getByText('取消', {exact:true})[press]()
  console.log('Form and feedback OK')
  assert.deepEqual(errors,[])
} finally {
  await browser?.close()
  await server.close()
}
