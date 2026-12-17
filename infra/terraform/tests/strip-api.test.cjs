const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { test } = require('node:test')
const { runInNewContext } = require('node:vm')

const source = readFileSync(join(__dirname, '..', 'strip-api.js'), 'utf8')
const handler = runInNewContext(source + '\nhandler')

for (const [method, uri, upstream] of [
  ['GET', '/api/v1/governance/dashboard', '/v1/governance/dashboard'],
  ['POST', '/api/v1/governance/keys', '/v1/governance/keys'],
  ['PUT', '/api/v1/governance/keys/demo/limit', '/v1/governance/keys/demo/limit'],
  ['DELETE', '/api/v1/governance/keys/demo', '/v1/governance/keys/demo'],
  ['GET', '/assets/api/app.js', '/assets/api/app.js'],
]) {
  test(method + ' ' + uri, () => {
    const request = {
      method,
      uri,
      headers: { authorization: { value: 'Bearer synthetic' } },
      querystring: { cursor: { value: 'fixture' } },
    }
    const expected = structuredClone(request)
    expected.uri = upstream
    assert.deepEqual(handler({ request }), expected)
  })
}
