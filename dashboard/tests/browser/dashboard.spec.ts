import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

const fixture: Record<string, string> = JSON.parse(readFileSync(
  process.env.APERTURE_DEMO_KEYS ?? '../.reports/demo/keys.json', 'utf8',
))

async function signIn(page: Page, token: string) {
  await page.getByLabel('Virtual key', { exact: true }).fill(token)
  await page.getByRole('button', { name: 'Open dashboard' }).click()
}

const reportPath = '**/api/v1/governance/dashboard?*'

test('team lead reads ledger, refreshes and filters paged usage', async ({ page }) => {
  await page.goto('/')
  const input = page.getByLabel('Virtual key', { exact: true })
  await input.focus()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Open dashboard' })).toBeFocused()
  await signIn(page, fixture.lead)
  await expect(page.getByText('demo-team · Team Lead')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Virtual keys' })).toHaveCount(0)
  for (const amount of ['$1.00', '$0.000000041', '$0.00000027', '$0.999999689']) {
    await expect(page.getByText(amount, { exact: true }).and(page.locator('.metric-value'))).toBeVisible()
  }
  await expect(page.getByRole('columnheader', { name: 'Actual charge' })).toBeVisible()
  await expect(page.getByText(/Estimated cache savings are unavailable/)).toBeVisible()
  await expect(page.getByRole('columnheader', { name: /estimated savings/i })).toHaveCount(0)
  await expect(page.getByRole('status')).toContainText('Reporting can lag behind the ledger.')

  let resume: () => void = () => {}
  const paused = new Promise<void>(resolve => { resume = resolve })
  await page.route(reportPath, async route => {
    await paused
    await route.continue()
  }, { times: 1 })
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  try {
    await expect(page.getByRole('main')).toHaveAttribute('aria-busy', 'true')
    await expect(page.getByRole('status')).toContainText('Loading…')
  } finally {
    resume()
  }
  await expect(page.getByRole('status')).toContainText('Read ')
  await expect(page.getByRole('row')).toHaveCount(26)
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect(page.getByRole('row')).toHaveCount(3)
  await expect(page.getByRole('button', { name: 'Next page' })).toHaveCount(0)

  await page.getByLabel('Usage model').fill('gpt-4o-mini')
  await page.getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByRole('heading', { name: 'Reported requests · gpt-4o-mini' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'gpt-4o-mini', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('cell', { name: 'gpt-4o', exact: true })).toHaveCount(0)

  await page.route(reportPath, route => route.fulfill({ status: 503 }), { times: 1 })
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('Report unavailable. Try again.')
  await page.getByLabel('UTC month').fill('2000-01')
  await page.getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByText('No budget configured for this month.')).toBeVisible()
  await expect(page.getByText('No matching requests on this page.')).toBeVisible()
})

test('admin issues, edits and revokes a tenant key', async ({ page }) => {
  await page.goto('/')
  await signIn(page, fixture.admin)
  await page.getByRole('button', { name: 'Manage keys' }).click()
  await expect(page.getByText('Current key')).toBeVisible()
  page.on('dialog', dialog => { void dialog.accept() })
  await page.getByRole('button', { name: 'Create key' }).click()
  const revealed = page.getByLabel('Copy this key now. It is shown once.')
  await expect(revealed).toBeVisible()
  const secret = await revealed.inputValue()
  if (!/^sk-gw-[0-9a-f]{64}$/.test(secret)) throw new Error('Key issuance did not return a valid credential')
  const id = 'v1-' + createHash('sha256').update(secret).digest('hex')
  await page.getByRole('button', { name: 'Dismiss' }).click()
  await expect(revealed).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Create key' })).toBeEnabled()
  const role = page.getByLabel('Role for ' + id, { exact: true })
  await role.selectOption('Team Lead')
  await expect(role).toHaveValue('Team Lead')
  const limit = page.getByLabel('Monthly USD limit for ' + id, { exact: true })
  await limit.fill('0.5')
  const row = page.getByRole('row').filter({ has: role })
  await row.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('button', { name: 'Refresh keys' })).toBeEnabled()
  await page.getByRole('button', { name: 'Refresh keys' }).click()
  await expect(limit).toHaveValue('0.5')
  await expect(role).toHaveValue('Team Lead')

  const foreign = await page.request.delete('/api/v1/governance/keys/' + fixture.outsideId, {
    headers: { Authorization: 'Bearer ' + fixture.admin },
  })
  expect(foreign.status()).toBe(409)
  await page.getByRole('button', { name: 'Sign out' }).click()
  await signIn(page, secret)
  await expect(page.getByText('demo-team · Team Lead')).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await signIn(page, fixture.admin)
  await page.getByRole('button', { name: 'Manage keys' }).click()
  await row.getByRole('button', { name: 'Revoke' }).click()
  await expect(page.getByRole('row').filter({ has: page.getByTitle(id) }).getByText('Revoked', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await signIn(page, secret)
  await expect(page.getByRole('alert')).toHaveText('Invalid or revoked key.')
})

test('tenant and role boundaries are enforced by the same-origin API', async ({ page }) => {
  await page.goto('/')
  await signIn(page, fixture.developer)
  await expect(page.getByRole('alert')).toHaveText('A team lead or admin key is required.')
  await signIn(page, fixture.outside)
  await expect(page.getByText('demo-other · Admin')).toBeVisible()
  await expect(page.getByText('No matching requests on this page.')).toBeVisible()
  const storage = await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie])
  expect(storage).toEqual([0, 0, ''])
})
