import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { chromium } from '@playwright/test'

const repo = path.resolve(import.meta.dirname, '..')
const browser = await chromium.connectOverCDP('http://127.0.0.1:9225')
try {
  const pages = browser.contexts()[0].pages()
  const main = pages.find(page => !page.url().includes('win=overlay'))
  const overlay = pages.find(page => page.url().includes('win=overlay'))
  assert(main && overlay)
  await overlay.waitForTimeout(2500)
  const appAnswers = await main.evaluate(() => window.__realpath2SentAnswers.length)
  const approvalChips = await overlay.getByRole('alertdialog').count()
  assert.equal(appAnswers, 0)
  assert.equal(approvalChips, 0)
  await overlay.screenshot({ path: path.join(repo, 'handoffs/realpath2-approval-still-cleared.png') })
  fs.writeFileSync(path.join(repo, 'handoffs/realpath2-late.json'), `${JSON.stringify({ appAnswers, approvalChips, additionalWaitMs: 2500 })}\n`)
} finally {
  await browser.close()
}
