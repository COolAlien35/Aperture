import type { Reporter, TestCase, TestResult } from '@playwright/test/reporter'

export default class BrowserReport implements Reporter {
  onTestEnd(test: TestCase, result: TestResult) {
    const safe = (message: string) => message.replace(/sk-gw-[0-9a-f]{64}/gi, '[credential removed]')
    console.log(JSON.stringify({
      name: test.title,
      status: result.status,
      duration_ms: result.duration,
      errors: result.errors.map(error => safe(error.message ?? 'Browser test failed')),
    }))
  }

  onError(error: { message?: string }) {
    console.error((error.message ?? 'Browser runner failed').replace(/sk-gw-[0-9a-f]{64}/gi, '[credential removed]'))
  }
}
