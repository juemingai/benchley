import { expect, test, type Page } from '@playwright/test'

const upstream = 'http://127.0.0.1:18889'
const key = 'benchley-demo'
const normal = 'claude-sonnet-4-6'
const cut = 'claude-test-cut'
const nonStream = 'claude-test-json'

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
  await expect(page.getByRole('button', { name: '开始测试' })).toBeDisabled()
  await page.getByRole('checkbox', { name: normal }).check()
  await page.getByLabel('搜索模型').press('Enter')
  await expect(page.getByRole('button', { name: '开始测试' })).toBeEnabled()
})

for (const scenario of [
  { protocol: 'anthropic', models: [normal], path: '/v1/messages', raw: 'message_stop' },
  { protocol: 'chat', models: [normal, cut], path: '/v1/chat/completions', raw: '[DONE]' },
  {
    protocol: 'responses',
    models: [normal, nonStream],
    path: '/v1/responses',
    raw: 'response.completed',
  },
]) {
  test(scenario.protocol + ' 流式评测、脱敏详情与历史报告', async ({ page }) => {
    const provider = '模拟服务商 ' + scenario.protocol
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
    const progressStream = page.waitForRequest((req) => req.resourceType() === 'eventsource')
    await page.getByRole('button', { name: '开始测试' }).click()
    await expect(page).toHaveURL(/#task\/[0-9a-f]{32}$/)
    await progressStream
    await expect(page.getByRole('heading', { name: provider })).toBeVisible()
    const progress = page.getByRole('progressbar', { name: '整体评测进度' })
    await expect(progress).toHaveAttribute('max', String(175 * scenario.models.length))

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
    await expect(page.getByText('通过率', { exact: true })).toBeVisible()
    await expect(page.getByRole('row', { name: /参数验证/ })).toBeVisible()
    await expect(progress).toHaveJSProperty('position', 1, { timeout: 40_000 })
    await page.reload()
    await expect(progress).toHaveJSProperty('position', 1)
    await page.getByRole('navigation').getByRole('link', { name: '历史任务' }).click()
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
