import { chromium, expect } from '@playwright/test'
import { readFileSync, readdirSync } from 'node:fs'

const base = 'http://127.0.0.1:13000'
const dir = 'monitoring/grafana/dashboards'
const browser = await chromium.launch()
try {
  const page = await browser.newPage({ viewport: { width: 1680, height: 2400 } })
  for (const file of readdirSync(dir).filter(name => name.endsWith('.json'))) {
    const { uid, panels } = JSON.parse(readFileSync(dir + '/' + file, 'utf8'))
    await page.goto(base + '/d/' + uid + '/fixture?var-prometheus=fixture&from=now-15m&to=now&kiosk')
    for (const panel of panels) {
      await expect(page.getByText(panel.title, { exact: true }).first()).toBeVisible({ timeout: 30000 })
    }
    await expect.poll(() => page.locator('canvas').count(), { timeout: 30000 })
      .toBeGreaterThanOrEqual(panels.filter(p => p.type === 'timeseries').length)
    await expect(page.getByText(/^(No data|Panel plugin not found|Query error)$/)).toHaveCount(0)
    await page.screenshot({ path: '.reports/grafana/' + uid + '.png', fullPage: true })
    console.log(uid, panels.length, 'panel titles visible')
  }
} finally {
  await browser.close()
}
