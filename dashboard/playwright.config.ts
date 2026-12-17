import { defineConfig } from '@playwright/test'

const url = process.env.APERTURE_DEMO_URL
if (!url || new URL(url).origin !== url || new URL(url).hostname !== '127.0.0.1') {
  throw new Error('Set APERTURE_DEMO_URL to the loopback origin from make demo-url')
}

export default defineConfig({
  testDir: './tests/browser',
  testMatch: '*.spec.ts',
  workers: 1,
  timeout: 45_000,
  reporter: [['./tests/browser/report.ts']],
  use: { baseURL: url, browserName: 'chromium', screenshot: 'off', video: 'off', trace: 'off' },
})
