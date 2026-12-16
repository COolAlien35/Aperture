import { after, test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' })
after(() => server.close())
const { default: App, Budget } = await server.ssrLoadModule('/src/App.jsx')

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
})

test('missing budget is distinct from a zero balance', () => {
  const html = renderToStaticMarkup(createElement(Budget, { budget: null }))
  assert.match(html, /No budget configured/)
  assert.doesNotMatch(html, /\$0/)
})
