import { defineConfig } from '@playwright/test'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const venv = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
const python = existsSync(join(root, venv)) ? venv : 'python3'
const baseURL = 'http://127.0.0.1:18890'
const localServer = {
  cwd: root,
  reuseExistingServer: false,
  gracefulShutdown: { signal: 'SIGINT' as const, timeout: 5000 },
}

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  use: {
    baseURL,
    channel: process.env.PLAYWRIGHT_CHANNEL || 'chrome',
    locale: 'zh-CN',
    screenshot: 'only-on-failure',
  },
  webServer: [
    { ...localServer, command: python + ' tests/mock_provider.py --port 18889', port: 18889 },
    {
      ...localServer,
      command: python + ' frontend/e2e/server.py',
      url: baseURL + '/api/health',
      env: { BENCHLEY_ALLOWED_HOSTS: '127.0.0.1:18889' },
    },
  ],
})
