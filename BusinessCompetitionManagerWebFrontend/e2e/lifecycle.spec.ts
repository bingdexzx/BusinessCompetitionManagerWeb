import { expect, test, type Page } from '@playwright/test'

// 由 Django 测试运行器提供一次性账号和真实 ASGI 回环地址。
const origin = process.env.GIPFEL_E2E_ORIGIN ?? ''
const cid = process.env.GIPFEL_E2E_CID
const base = `/competitions/${cid}`

async function login(page: Page, user: string) {
  await page.goto('/login')
  await page.getByPlaceholder('用户名').fill(user)
  await page.getByPlaceholder('密码').fill(process.env.GIPFEL_E2E_PASSWORD!)
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await expect(page).toHaveURL(origin + '/competitions')
  await expect(page.getByText('多角色验收赛').first()).toBeVisible()
}

test('多角色办赛：合同、删除同步、回退提示、结算导出和集体颁奖', async ({ browser }) => {
  expect(origin).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
  const director = await browser.newPage()
  const manager = await browser.newPage()
  const player = await browser.newPage()
  const errors: string[] = []
  for (const page of [director, manager, player]) {
    page.on('pageerror', error => errors.push(error.message))
    page.on('response', response => {
      if (response.status() >= 500) errors.push(new URL(response.url()).pathname)
    })
  }
  try {
    await login(director, 'director')
    await login(manager, 'manager')
    await login(player, 'buyer')
    await manager.goto(base + '/contracts')
    await expect(manager.getByText('验收借款').first()).toBeVisible()
    await director.goto(base + '/contracts')
    await director.getByText('验收借款').first().click()
    await expect(director.getByText('财年已关闭', { exact: true })).toBeVisible()
    await expect(director.getByText(/已落账合同保留历史记录/)).toBeVisible()
    await expect(director.getByRole('group', { name: '合同操作' }).getByRole('button')).toHaveCount(0)
    await director.getByRole('tab', { name: '生效版本' }).click()
    await director.getByText(/第 1 版 ·/).first().click()
    await expect(director.getByRole('tabpanel', { name: '生效版本' })).toContainText('manager')
    const events: string[] = []
    player.on('websocket', socket => {
      events.push('opened')
      socket.on('close', () => events.push('closed'))
      socket.on('framereceived', frame => {
        const { type, resource, action, competitionId } = JSON.parse(String(frame.payload))
        events.push([type, resource, action, competitionId].join('/'))
      })
    })
    await player.goto(base + '/stocks')
    const quote = player.getByText('验收股份', { exact: true })
    await expect(quote.first()).toBeVisible()
    await expect.poll(() => events).toContain(`resource:subscribed///${cid}`)
    await director.goto(base + '/stocks/admin')
    const row = director.getByRole('row').filter({ hasText: '验收股份' })
    await row.getByRole('button', { name: '删除' }).click()
    await director.getByRole('dialog').getByRole('button', { name: '删除' }).click()
    await expect(row).toHaveCount(0)
    await expect.poll(() => events).toContain(`resource:changed/stock/deleted/${cid}`)
    await expect(quote).toHaveCount(0)
    await expect(player.getByText('交易股份', { exact: true }).first()).toBeVisible()

    await player.goto(base + '/stocks/manage')
    const spare = player.getByText('验收备用账户')
    await expect(spare).toBeVisible()
    const account = director.getByRole('row').filter({ hasText: '验收备用账户' })
    await account.getByRole('button', { name: '删除' }).click()
    await director.getByRole('dialog').getByRole('button', { name: '删除' }).click()
    await expect(account).toHaveCount(0)
    await expect(spare).toHaveCount(0)
    await expect(player.getByText('buyer交易账户')).toBeVisible()

    await director.goto(base + '/stocks')
    const round = director.getByText(/轮次：\s*\d+/)
    await expect(round).toBeVisible()
    const initial = Number((await round.innerText()).split('：')[1])
    await director.getByRole('button', { name: '自动推进', exact: true }).click()
    await director.getByRole('spinbutton').fill('10')
    await director.getByRole('button', { name: '开启自动推进' }).click()
    const stop = director.getByRole('button', { name: '停止自动推进' })
    await expect(stop).toBeVisible()
    await director.reload()
    await expect(stop).toBeVisible()
    const manual = director.getByRole('button', { name: '推进轮次' })
    await expect(manual).toBeDisabled()
    await expect(round).toHaveText(`轮次：${initial + 1}`, { timeout: 20000 })
    await stop.click()
    await expect(manual).toBeEnabled()
    await director.goto(base)
    await director.getByRole('button', { name: '结束比赛并结算' }).click()
    await director.getByRole('button', { name: /^确\s*认$/ }).click()
    await expect(director.getByRole('button', { name: '结算已完成关闭' })).toBeVisible()
    await director.getByRole('button', { name: '回退状态' }).click()
    await director.getByText('回退到「进行中」').click()
    const prompt = director.getByRole('dialog')
    await expect(prompt).toContainText('不会恢复历史经营数据')
    await expect(prompt).toContainText('2 家公司、1 份合同')
    await prompt.getByRole('button', { name: '取消' }).click()

    await director.goto(base + '/settlement')
    await director.getByRole('button', { name: '试算', exact: true }).click()
    const preview = director.getByRole('dialog', { name: /结算试算/ })
    await expect(preview.getByRole('row').filter({ hasText: '乙方公司' })).toContainText('期末现金：100')
    await expect(preview.getByRole('row').filter({ hasText: '甲方公司' })).toContainText('期末现金：0')
    await preview.getByRole('button', { name: '关闭', exact: true }).click()
    await director.getByRole('button', { name: '开始结算' }).click()
    await director.getByRole('dialog').getByRole('button', { name: '开始结算' }).click()
    await expect(director.getByText('2 条名次记录')).toBeVisible()
    const downloading = director.waitForEvent('download')
    await director.getByRole('button', { name: '导出报告' }).click()
    const report = await downloading
    expect(report.suggestedFilename()).toBe('结算报告.xlsx')
    expect(await report.failure()).toBeNull()

    await director.getByText('请选择奖项', { exact: true }).click()
    await director.getByRole('option', { name: /优胜团队/ }).click()
    await director.locator('.grant-field').filter({ hasText: '获奖公司' }).getByRole('combobox').click()
    await director.getByRole('option', { name: '乙方公司' }).click()
    await director.getByRole('button', { name: '发放', exact: true }).click()
    const confirm = director.getByRole('dialog', { name: '发放奖项' })
    await expect(confirm).toContainText('乙方公司')
    await confirm.getByRole('button', { name: '发放', exact: true }).click()
    await expect(director.getByText('奖项已发放，共写入 2 人的档案记录')).toBeVisible()
    const grant = director.getByRole('row').filter({ hasText: '乙方公司（2 人）' })
    await expect(grant).toContainText('优胜团队')
    expect(errors).toEqual([])
  } finally {
    await Promise.all([director.close(), manager.close(), player.close()])
  }
})
