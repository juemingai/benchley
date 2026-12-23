import { expect, test, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'

const upstream = 'http://127.0.0.1:18889'
const key = 'benchley-demo'
const normal = 'claude-sonnet-4-6'
const cut = 'claude-test-cut'
const nonStream = 'claude-test-json'
const opus = 'claude-opus-5-6'

// 任务完成时的解读提醒会遮挡页面，与解读无关的用例直接关闭。
const dismissPrompt = (page: Page) =>
  page.addLocatorHandler(page.getByRole('button', { name: '暂不生成' }), (button) => button.click())

async function configure(page: Page, provider: string) {
  await page.goto('/')
  await expect(page.getByRole('button', { name: /ChatGPT/ })).toBeDisabled()
  await expect(page.getByRole('button', { name: /Gemini/ })).toBeDisabled()
  await page.getByRole('button', { name: /Claude/ }).click()
  await page.getByLabel('提供商名称').fill(provider)
  await page.getByLabel('请求地址').fill(upstream + '/v1/')
  await page.getByLabel('API Key').fill(key)
  await page.getByRole('button', { name: '高级选项' }).click()
  await expect(page.getByLabel('上游格式')).toHaveValue('anthropic')
  await expect(page.getByLabel('认证字段')).toHaveValue('bearer')
}

const chooseChannel = (page: Page, name = /Claude 订阅号/) =>
  page.getByRole('group', { name: '模型渠道' }).getByRole('radio', { name }).check()

test('桌面主导航位于内容左侧，切换任务页面时更新选中项', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/')
  const nav = page.getByRole('navigation', { name: '主导航' })
  const main = page.getByRole('main')
  const create = nav.getByRole('link', { name: '新建任务' })
  const history = nav.getByRole('link', { name: '历史任务' })
  await expect(create).toHaveAttribute('aria-current', 'page')
  const right = await nav.evaluate((el) => el.getBoundingClientRect().right)
  const left = await main.evaluate((el) => el.getBoundingClientRect().left)
  expect(right).toBeLessThanOrEqual(left)

  await history.click()
  await expect(main.getByRole('heading', { name: '历史任务' })).toBeVisible()
  await expect(history).toHaveAttribute('aria-current', 'page')
  await expect(create).not.toHaveAttribute('aria-current', 'page')
  await create.click()
  await expect(main.getByRole('heading', { name: '新建任务' })).toBeVisible()
  await expect(create).toHaveAttribute('aria-current', 'page')
  await expect(history).not.toHaveAttribute('aria-current', 'page')
})

test('手机侧边菜单支持按 Esc 恢复焦点，跳转后自动收起', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/')
  const open = page.getByRole('button', { name: '打开菜单' })
  const menu = page.getByRole('dialog')
  await open.click()
  await expect(menu.getByRole('button', { name: '关闭菜单' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(menu).toBeHidden()
  await expect(open).toBeFocused()

  for (const name of ['历史任务', '新建任务']) {
    await open.click()
    await menu.getByRole('link', { name }).click()
    await expect(menu).toBeHidden()
    await expect(page.getByRole('heading', { name })).toBeVisible()
    await expect(page.getByRole('main')).toBeFocused()
  }
})

test('窄屏下修正错误凭据，修改配置后须重新连接', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await configure(page, '移动端模拟')
  const connect = page.getByRole('button', { name: '测试连接' })
  const list = page.getByRole('button', { name: '获取模型列表' })
  await page.getByLabel('API Key').fill('wrong-demo-token')
  await connect.click()
  await expect(page.getByRole('alert')).toContainText('401')
  await expect(list).toHaveCount(0)
  await page.getByLabel('API Key').fill(key)
  await connect.click()
  await expect(list).toBeEnabled()
  await page.getByLabel('认证字段').selectOption('x-api-key')
  await expect(list).toHaveCount(0)
  await expect(connect).toBeEnabled()
  await connect.click()
  await list.click()
  await page.getByLabel('搜索模型').fill('sonnet')
  await expect(page.getByRole('checkbox', { name: normal })).toBeVisible()
  await expect(page.getByRole('checkbox')).toHaveCount(1)
  const next = page.getByRole('button', { name: '下一步' })
  await expect(next).toBeDisabled()
  await page.getByRole('checkbox', { name: normal }).check()
  await page.getByLabel('搜索模型').press('Enter')
  await next.click()

  await expect(page.getByRole('heading', { name: '选择测试项目' })).toBeFocused()
  const start = page.getByRole('button', { name: '开始测试' })
  const align = page.getByRole('checkbox', { name: /参数对齐测试/ })
  await expect(page.getByRole('checkbox', { checked: true })).toHaveCount(7)
  await expect(align).not.toBeChecked()
  await expect(page.getByText(/检查平台是否支持、是否真正生效/)).toBeVisible()
  await expect(page.getByRole('radio', { name: /^同步/ })).toBeChecked()
  await expect(page.getByRole('radio', { name: /^1 轮/ })).toBeChecked()
  // 渠道没有默认值，选择后才能开始测试。
  await expect(page.getByText('请先选择被测模型的渠道')).toBeVisible()
  await expect(start).toBeDisabled()
  await chooseChannel(page)
  await expect(start).toBeEnabled()
  await expect(page.getByText('每个模型运行 43 条用例')).toBeVisible()
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBe(0)

  await page.getByRole('button', { name: '全选' }).click()
  await expect(align).toBeChecked()
  await expect(page.getByText('每个模型运行 167 条用例')).toBeVisible()
  await expect(page.getByText(`${normal} 没有「Claude 订阅号」基线`)).toBeVisible()
  for (const box of await page.getByRole('checkbox').all()) await box.uncheck()
  await expect(start).toBeDisabled()
  await page.getByRole('button', { name: '恢复默认' }).click()
  await expect(page.getByRole('checkbox', { checked: true })).toHaveCount(7)
  await expect(page.getByRole('radio', { name: /Claude 订阅号/ })).toBeChecked()
  await expect(start).toBeEnabled()
  // 返回修改模型后保留已选项目。
  await page.getByRole('checkbox', { name: /稳定性并发/ }).uncheck()
  await page.getByRole('button', { name: '上一步' }).click()
  await next.click()
  await expect(page.getByRole('checkbox', { name: /稳定性并发/ })).not.toBeChecked()
})

test('默认同步运行七大板块', async ({ page }, testInfo) => {
  await dismissPrompt(page)
  await configure(page, '默认同步')
  await page.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('button', { name: '获取模型列表' }).click()
  await page.getByRole('checkbox', { name: normal }).check()
  await page.getByRole('button', { name: '下一步' }).click()
  await chooseChannel(page)
  await page.getByRole('button', { name: '开始测试' }).click()
  const progress = page.getByRole('progressbar', { name: '整体评测进度' })
  await expect(progress).toHaveAttribute('max', '43')
  await expect(progress).toHaveJSProperty('position', 1, { timeout: 40_000 })

  await page.getByText('测试配置').click()
  await expect(page.getByText('同步', { exact: true })).toBeVisible()
  await expect(page.getByText('1 轮', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: /model 回显严格核对/ }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer).toContainText('"stream": false')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '参数对齐' }).click()
  await expect(page.getByText('本次未选择参数对齐测试')).toBeVisible()
  await page.getByRole('button', { name: '测试汇总' }).click()
  await expect(page.getByLabel('评分总览')).toContainText('可靠性')
  for (const name of ['检测项', '身份真实性', '缓存命中率', '请求与用量'])
    await expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: '参数对齐测试' })).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('summary.png'), fullPage: true })

  // 检测项可直接打开用例详情，关闭后焦点回到原位置。
  const check = page.getByRole('button', { name: /图片识别/ })
  await check.click()
  await expect(drawer.getByText('请求记录')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(check).toBeFocused()

  await page.evaluate(() => (document.documentElement.dataset.theme = 'dark'))
  await page.screenshot({ path: testInfo.outputPath('summary-dark.png'), fullPage: true })
  await page.setViewportSize({ width: 375, height: 812 })
  // 缩小窗口后的第一帧可能尚未按新宽度排版，等布局稳定后再判断。
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
    )
    .toBe(0)
  await page.screenshot({ path: testInfo.outputPath('summary-mobile.png'), fullPage: true })
})

for (const scenario of [
  { protocol: 'anthropic', total: 167, models: [normal], path: '/v1/messages', raw: 'message_stop' },
  { protocol: 'chat', total: 148, models: [normal, cut], path: '/v1/chat/completions', raw: '[DONE]' },
  {
    protocol: 'responses',
    total: 148,
    models: [normal, nonStream],
    path: '/v1/responses',
    raw: 'response.completed',
  },
]) {
  test(scenario.protocol + ' 流式评测、脱敏详情与历史报告', async ({ page }) => {
    const provider = '模拟服务商 ' + scenario.protocol
    await dismissPrompt(page)
    await configure(page, provider)
    await page.getByLabel('上游格式').selectOption(scenario.protocol)
    if (scenario.protocol === 'chat') await page.getByLabel('认证字段').selectOption('x-api-key')
    await page.getByRole('button', { name: '添加请求头' }).click()
    await page.getByLabel('请求头名称 1').fill('X-Demo')
    await page.getByLabel('请求头值 1').fill('demo-header-secret')
    await page.getByRole('button', { name: '测试连接' }).click()
    await page.getByRole('button', { name: '获取模型列表' }).click()
    for (const model of scenario.models) {
      await page.getByRole('checkbox', { name: model }).check()
    }
    await page.getByRole('button', { name: '下一步' }).click()
    await chooseChannel(page)
    await page.getByRole('button', { name: '全选' }).click()
    await page.getByRole('radio', { name: /^流式/ }).check()
    const progressStream = page.waitForRequest((req) => req.resourceType() === 'eventsource')
    await page.getByRole('button', { name: '开始测试' }).click()
    await expect(page).toHaveURL(/#task\/[0-9a-f]{32}$/)
    await progressStream
    await expect(page.getByRole('heading', { name: provider })).toBeVisible()
    const progress = page.getByRole('progressbar', { name: '整体评测进度' })
    await expect(progress).toHaveAttribute('max', String(scenario.total * scenario.models.length))

    const firstCase = page.getByRole('button', { name: /业务问答/ })
    const drawer = page.getByRole('dialog')
    await expect(firstCase).toBeEnabled()
    await firstCase.click()
    await expect(drawer.getByText('请求记录')).toBeVisible()
    await expect(drawer).toContainText(scenario.path)
    await expect(drawer).toContainText('"stream": true')
    await expect(drawer).not.toContainText(key)
    await expect(drawer).not.toContainText('demo-header-secret')
    await drawer.getByRole('button', { name: '响应原文' }).click()
    await expect(drawer).toContainText(scenario.raw)
    await drawer.getByRole('button', { name: '关闭详情' }).click()
    await expect(drawer).toHaveCount(0)
    await expect(firstCase).toBeFocused()

    await page.getByRole('button', { name: '测试汇总' }).click()
    const overview = page.getByLabel('评分总览')
    await expect(overview).toBeVisible()
    await expect(page.getByRole('heading', { name: '参数对齐测试' })).toBeVisible()
    await expect(progress).toHaveJSProperty('position', 1, { timeout: 40_000 })
    // 任务结束后自动从暂定结果切换为最终结论。
    await expect(overview).toContainText('可靠性')
    await expect(overview).not.toContainText('暂定')
    if (scenario.models.length > 1) {
      await page.getByLabel('查看模型').selectOption('1')
      await expect(overview).toContainText('可靠性低')
    }
    await page.reload()
    await expect(progress).toHaveJSProperty('position', 1)
    const history = page.getByRole('navigation').getByRole('link', { name: '历史任务' })
    await expect(history).toHaveAttribute('aria-current', 'page')
    await history.click()
    await page.getByLabel('搜索任务').fill(provider)
    const entry = page.getByRole('link', { name: new RegExp(provider) })
    await expect(entry).toContainText('已完成')
    await entry.click()
    await expect(firstCase).toBeEnabled()
    if (scenario.models.length > 1) {
      await page.getByLabel('查看模型').selectOption('1')
      await expect(firstCase).toContainText('未通过')
      await firstCase.click()
      await expect(drawer.getByRole('alert')).toContainText(
        scenario.models[1] === cut ? '截断' : 'text/event-stream',
      )
      await drawer.getByRole('button', { name: '响应原文' }).click()
      await expect(drawer).toContainText(scenario.models[1] === cut ? '索引' : '非流式响应')
      await page.keyboard.press('Escape')
      await expect(drawer).toHaveCount(0)
    }
  })
}

test('参数对齐按所选渠道的基线逐项对比', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await dismissPrompt(page)
  await configure(page, '对齐平台')
  await page.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('button', { name: '获取模型列表' }).click()
  await page.getByRole('checkbox', { name: opus }).check()
  await page.getByRole('button', { name: '下一步' }).click()
  for (const box of await page.getByRole('checkbox').all()) await box.uncheck()
  await page.getByRole('checkbox', { name: /参数对齐测试/ }).check()
  await chooseChannel(page, /Amazon Bedrock/)
  await expect(page.getByText(`${opus} 没有「Amazon Bedrock」基线`)).toBeVisible()
  await chooseChannel(page)
  await expect(page.getByText(/没有.*基线，参数对齐将无法对比/)).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('channel.png'), fullPage: true })
  await page.getByRole('button', { name: '开始测试' }).click()
  const progress = page.getByRole('progressbar', { name: '整体评测进度' })
  await expect(progress).toHaveJSProperty('position', 1, { timeout: 40_000 })
  await page.getByText('测试配置').click()
  await expect(page.getByText('Claude 订阅号', { exact: true })).toBeVisible()
  await page.getByText('测试配置').click()

  await page.getByRole('button', { name: '参数对齐' }).click()
  await expect(page.getByText(/主基线：Claude 订阅号（claude-opus-5-6/)).toBeVisible()
  await expect(page.getByRole('list', { name: '对齐结论统计' }).getByRole('listitem')).toHaveCount(7)
  const table = page.getByRole('region', { name: '参数对齐明细' })
  const groups = table.locator('tbody')
  await expect(page.getByText(/显示 (\d+) \/ \1 个用例/)).toBeVisible()
  const total = await groups.count()
  expect(total).toBeGreaterThan(100)
  const overflow = () =>
    page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  // 常见桌面宽度下，无需横向滚动即可看到响应原文。
  for (const width of [1920, 1440]) {
    await page.setViewportSize({ width, height: 1000 })
    await expect.poll(() => table.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
    expect(await overflow()).toBe(0)
    await page.screenshot({ path: testInfo.outputPath(`align-${width}.png`), fullPage: true })
  }

  await page.getByLabel('对齐结论', { exact: true }).selectOption({ label: '③ 基线报错 · 平台 200' })
  await expect(groups.first().locator('.aligned.fail')).toContainText('③ 基线报错')
  expect(await groups.count()).toBeLessThan(total)
  await page.getByLabel('对齐结论', { exact: true }).selectOption('')
  await page.getByLabel('参数', { exact: true }).selectOption('system')
  await expect(groups.first().locator('code').first()).toContainText('system')
  await page.getByLabel('参数', { exact: true }).selectOption('')
  await page.getByLabel('搜索参数对齐').fill('业务问答')
  await expect(groups).toHaveCount(1)
  await expect(groups.locator('tr')).toHaveCount(2)
  const entry = groups.getByRole('button', { name: 'AN-BASIC-001' })
  await entry.click()
  await expect(page.getByRole('dialog').getByText('请求记录')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(entry).toBeFocused()
  await page.getByLabel('搜索参数对齐').fill('不存在的内容')
  await expect(page.getByText('没有符合条件的用例')).toBeVisible()
  await page.getByLabel('搜索参数对齐').fill('')

  // 窄窗口中表格横向滚动，表头吸顶、首列固定，页面本身不横向滚动。
  await page.setViewportSize({ width: 1024, height: 1000 })
  await table.evaluate((el) => el.scrollTo(300, 900))
  const offset = () =>
    table.evaluate((el) => {
      const head = el.querySelector('thead th')!.getBoundingClientRect()
      const box = el.getBoundingClientRect()
      return Math.round(Math.max(Math.abs(head.top - box.top), Math.abs(head.left - box.left)))
    })
  expect(await table.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0)
  expect(await offset()).toBeLessThanOrEqual(1)
  expect(await overflow()).toBe(0)
  await page.setViewportSize({ width: 1440, height: 1000 })
  await table.evaluate((el) => el.scrollTo(0, 0))
  await page.evaluate(() => (document.documentElement.dataset.theme = 'dark'))
  await page.screenshot({ path: testInfo.outputPath('align-dark.png'), fullPage: true })
  await page.setViewportSize({ width: 375, height: 812 })
  await expect.poll(overflow).toBe(0)
  await page.screenshot({ path: testInfo.outputPath('align-mobile.png'), fullPage: true })
})

test('详情区分截断预览与仅保留摘要的重试', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const taskId = 'a'.repeat(32)
  const task = '/api/tasks/' + taskId
  await page.route(task, (route) =>
    route.fulfill({
      json: {
        id: taskId,
        created: 1780000000,
        config: { protocol: 'anthropic', provider: '模拟服务商', header_names: [] },
        models: [normal],
        status: 'completed',
        cases: [
          {
            id: 'A01',
            key: 'basic_string',
            title: '业务问答',
            group: '基础对话',
            dimension: '参数验证',
            severity: 'P0',
            expected: '回答中包含“索引”',
            duration_ms: 2200,
            model: 0,
            seq: 0,
            requests: 2,
            applicable: true,
            status: 'passed',
          },
        ],
      },
    }),
  )
  const common = { round: 1, latency_ms: 100, truncated: true, raw_bytes: 2000000 }
  await page.route(task + '/cases/0/0', (route) =>
    route.fulfill({
      json: {
        attempts: [
          { ...common, retry: 0, status: 429, request: {}, raw_text: '上游响应' + 'a'.repeat(12000) },
          { ...common, retry: 1, status: 200, summary_only: true },
        ],
      },
    }),
  )
  await page.goto('/#task/' + taskId)
  await page.getByRole('button', { name: /业务问答/ }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer.getByRole('status')).toContainText('请求记录已截断，原始响应 2,000,000 字节')
  await drawer.getByRole('button', { name: '响应原文' }).click()
  await expect(drawer.getByRole('button', { name: /展开已保存内容/ })).toBeVisible()
  await drawer.getByLabel('选择请求').selectOption('1')
  await expect(drawer.getByRole('status')).toContainText('仅保留请求摘要')
  await expect(drawer.getByRole('button', { name: '响应原文' })).toHaveCount(0)
  await expect(drawer).not.toContainText('上游响应')
  await drawer.screenshot({ path: testInfo.outputPath('summary.png') })
  await drawer.getByLabel('选择请求').selectOption('0')
  await expect(drawer).toContainText('上游响应')
  await page.setViewportSize({ width: 1280, height: 900 })
  await drawer.screenshot({ path: testInfo.outputPath('preview.png') })
})

test('接入解读模型，任务完成后生成、查看并下载解读报告', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto('/')
  await page.getByRole('navigation').getByRole('link', { name: '设置' }).click()
  await expect(page.getByText('还没有接入任何模型')).toBeVisible()
  await page.getByRole('button', { name: '添加供应商' }).click()
  await page.getByLabel('提供商名称').fill('解读服务')
  await page.getByLabel('接口地址').fill(upstream)
  await page.getByLabel('API Key').fill(key)
  await page.getByRole('button', { name: '测试连接' }).click()
  await expect(page.getByText('连接成功')).toBeVisible()
  await page.getByRole('button', { name: '从接口拉取' }).click()
  const picker = page.getByRole('dialog')
  await picker.getByRole('checkbox', { name: normal }).check()
  await picker.getByRole('button', { name: '添加所选' }).click()
  await page.getByRole('group', { name: '模型 1' }).getByLabel('high', { exact: true }).check()
  await page.screenshot({ path: testInfo.outputPath('form.png'), fullPage: true })
  await page.getByRole('button', { name: '保存' }).click()
  await expect(page.getByLabel('报告解读模型')).toBeVisible()
  await expect(page.getByLabel('推理等级')).toHaveValue('')
  await page.screenshot({ path: testInfo.outputPath('settings.png'), fullPage: true })
  await page.getByRole('button', { name: '编辑' }).click()
  await expect(page.getByLabel('API Key')).toHaveValue('')
  await page.getByRole('button', { name: '取消' }).click()

  await configure(page, '解读任务')
  await page.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('button', { name: '获取模型列表' }).click()
  await page.getByRole('checkbox', { name: normal }).check()
  await page.getByRole('button', { name: '下一步' }).click()
  await chooseChannel(page)
  for (const box of await page.getByRole('checkbox').all()) await box.uncheck()
  await page.getByRole('checkbox', { name: /协议一致性/ }).check()
  await page.getByRole('button', { name: '开始测试' }).click()
  const prompt = page.getByRole('dialog', { name: '测试已完成，是否生成解读报告？' })
  await expect(prompt).toBeVisible({ timeout: 40_000 })
  await page.screenshot({ path: testInfo.outputPath('prompt.png') })
  await prompt.getByRole('button', { name: '生成解读报告' }).click()
  await expect(page.getByText('模拟结论：可在限定范围内接入。')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('heading', { name: '接入建议' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '复核记录' })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('analysis.png'), fullPage: true })

  await page.getByText('重新生成', { exact: true }).click()
  await page.getByLabel('允许 AI 复测可疑用例').check()
  await expect(page.getByText('凭据会发送到')).toContainText(upstream)
  await page.getByLabel('解读任务 的 API Key').fill(key)
  await page.screenshot({ path: testInfo.outputPath('retest.png'), fullPage: true })
  const started = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith('/analysis'))
  await page.getByRole('button', { name: '重新生成解读' }).click()
  expect((await started).postDataJSON()).toEqual({ retest: { api_key: key, headers: {} } })
  await expect(page.getByText('重新生成', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('模拟结论：可在限定范围内接入。')).toBeVisible()

  await page.locator('.ref').first().click()
  await expect(page.getByRole('dialog').getByText('请求记录')).toBeVisible()
  await page.keyboard.press('Escape')

  const downloading = page.waitForEvent('download')
  await page.getByRole('link', { name: '下载 HTML 报告' }).click()
  const file = testInfo.outputPath('report.html')
  await (await downloading).saveAs(file)
  const html = readFileSync(file, 'utf8')
  expect(html).toContain('模拟结论')
  expect(html).not.toContain(key)

  await page.setViewportSize({ width: 375, height: 812 })
  const overflow = () =>
    page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  await expect.poll(overflow).toBe(0)
  await page.screenshot({ path: testInfo.outputPath('mobile.png'), fullPage: true })
  await page.goto('/#settings')
  await expect(page.getByLabel('报告解读模型')).toBeVisible()
  await expect.poll(overflow).toBe(0)
  await page.evaluate(() => (document.documentElement.dataset.theme = 'dark'))
  await page.goto('file://' + file)
  await expect(page.getByRole('heading', { name: '解读任务 报告解读' })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('download.png'), fullPage: true })
})
