import { after, test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
after(() => server.close())
const { default: App, Budget } = await server.ssrLoadModule('/src/App.tsx')

test('starts signed out without a default identity', () => {
  const html = renderToStaticMarkup(createElement(App))
  assert.match(html, /type="password"/)
  assert.doesNotMatch(html, /Reported requests/)
})

test('budget preserves nano-USD across large integer balances', () => {
  const budget = { available: '12345678901234567', settled: '41', reserved: '0' }
  const html = renderToStaticMarkup(createElement(Budget, { budget }))
  assert.ok(html.includes('$12,345,678.901234608'))
  assert.ok(html.includes('$0.000000041'))
  assert.ok(html.includes('$0.00'))
  assert.match(html, /Settled spend shows actual charges/)
  assert.match(html, /Estimated cache savings are unavailable/)
})

test('missing budget is distinct from a zero balance', () => {
  const html = renderToStaticMarkup(createElement(Budget, { budget: null }))
  assert.match(html, /No budget configured/)
  assert.doesNotMatch(html, /\$0/)
})

const { KeyList, nanoAmount } = await server.ssrLoadModule('/src/Keys.tsx')

test('only active keys other than the current credential have edit controls', () => {
  const items = [
    {id: 'current', active: true, current: true, role: 'Admin'},
    {id: 'old', active: false, role: 'Team Lead'},
    {id: 'editable', active: true, role: 'Developer'}
  ]
  const html = renderToStaticMarkup(createElement(KeyList, {items}))
  assert.match(html, /Current key/)
  assert.match(html, /Revoked/)
  assert.equal(html.match(/<select/g).length, 1)
  assert.match(html, /Role for editable/)
  assert.equal(html.match(/>Revoke</g).length, 1)
})

test('key limits preserve nano-USD precision and distinguish zero from removal', async () => {
  assert.equal(nanoAmount(''), null)
  assert.equal(nanoAmount('0'), '0')
  assert.equal(nanoAmount('0.000000001'), '1')
  assert.equal(nanoAmount('999999999.999999999'), '999999999999999999')
})
