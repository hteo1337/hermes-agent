import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { chromium, expect } from '@playwright/test'
import { openBackendRpc } from './realpath2-rpc.mjs'

const repo = path.resolve(import.meta.dirname, '..')
const output = { sourceCommit: '2fdeac4516', check3: 'FAIL', check5: 'FAIL' }
let browser
let rpc
try {
  browser = await chromium.connectOverCDP('http://127.0.0.1:9225')
  const context = browser.contexts()[0]
  const main = context.pages().find(page => !page.url().includes('win=overlay'))
  assert(main, 'main renderer is attached over DevTools')
  await expect(main.getByRole('button', { name: 'Open settings', exact: true })).toBeVisible({ timeout: 90_000 })

  // Check 5: scanner and atlas controls, Settings search, selection, sprite.
  const local = await main.evaluate(async () => ({
    list: await window.hermesDesktop.localPets.list(),
    atlasLength: (await window.hermesDesktop.localPets.atlas('probe_pet'))?.length ?? 0,
    traversal: await window.hermesDesktop.localPets.atlas('../etc')
  }))
  assert(local.list.pets.some(pet => pet.id === 'probe_pet' && pet.displayName === 'Probe Pet'))
  assert(local.atlasLength > 0)
  assert.equal(local.traversal, null)
  output.localIpc = { ids: local.list.pets.map(pet => pet.id), atlasLength: local.atlasLength, traversalRejected: true }

  await main.getByRole('button', { name: 'Open settings', exact: true }).click()
  await main.getByRole('button', { name: 'Appearance', exact: true }).click()
  await main.getByRole('button', { name: 'Pet', exact: true }).click()
  await main.getByPlaceholder('Search pets…').fill('Probe Pet')
  const row = main.getByRole('button', { name: /Probe Pet.*probe_pet/i })
  await expect(row).toBeVisible({ timeout: 10_000 })
  await main.screenshot({ path: path.join(repo, 'handoffs/realpath2-local-pet-picker.png') })
  await row.click()
  await expect.poll(() => main.evaluate(() => [...document.querySelectorAll('canvas')].some(canvas => {
    const rect = canvas.getBoundingClientRect()
    return rect.width >= 45 && rect.height >= 45
  })), { timeout: 5_000 }).toBe(true)
  await main.screenshot({ path: path.join(repo, 'handoffs/realpath2-local-pet-render.png') })
  output.check5 = 'PASS'
  output.localRender = { selected: 'probe_pet', visibleSpriteMinPx: 45 }

  await main.getByRole('button', { name: 'Close settings', exact: true }).click()
  await expect(main.getByPlaceholder('Search pets…')).toHaveCount(0)

  // Check 3: a real queued approval while pet mode hides main. The second
  // client uses approval.respond directly; the pet must send no answer.
  const editor = main.locator('[data-slot="composer-rich-input"][role="textbox"]').last()
  await expect(editor).toBeVisible()
  await editor.fill('E2E_APPROVAL_COMMAND_TRIGGER — request one approval for the local mock probe.')
  await editor.press('Enter')
  await expect(main.getByRole('alertdialog')).toBeVisible({ timeout: 90_000 })
  const pet = main.locator('div[style*="cursor: grab"][style*="position: fixed"]').first()
  await expect(pet).toBeVisible()
  const overlayPromise = context.waitForEvent('page', { predicate: page => page.url().includes('win=overlay'), timeout: 15_000 })
  await pet.click({ modifiers: ['Shift'] })
  const overlay = await overlayPromise
  await expect(overlay.getByRole('alertdialog')).toBeVisible({ timeout: 15_000 })
  await overlay.evaluate(() => {
    window.__realpath2States = []
    window.__realpath2Off = window.hermesDesktop.petOverlay.onState(state => window.__realpath2States.push(state))
    window.hermesDesktop.petOverlay.control({ type: 'ready' })
  })
  await expect.poll(() => overlay.evaluate(() => window.__realpath2States.at(-1)?.chips?.some(chip => chip.kind === 'approval') ?? false), { timeout: 3_000 }).toBe(true)
  const chip = await overlay.evaluate(() => window.__realpath2States.at(-1).chips.find(chip => chip.kind === 'approval'))
  assert(chip.requestId && chip.sessionId)
  await overlay.screenshot({ path: path.join(repo, 'handoffs/realpath2-approval-pending.png') })

  await main.evaluate(() => {
    window.__realpath2SentAnswers = []
    const original = WebSocket.prototype.send
    WebSocket.prototype.send = function (frame) {
      try {
        const parsed = JSON.parse(String(frame))
        if (parsed.method === 'approval.respond') window.__realpath2SentAnswers.push(parsed.params)
      } catch {}
      return original.call(this, frame)
    }
  })
  const root = fs.readFileSync(path.join(repo, 'handoffs/realpath2-root.path'), 'utf8').trim()
  const appLog = fs.readFileSync(path.join(root, 'home/logs/desktop.log'), 'utf8')
  const port = Number(/HERMES_BACKEND_READY port=(\d+)/.exec(appLog)?.[1])
  assert(port > 0, 'bundled backend ready port logged')
  rpc = await openBackendRpc(port)
  const before = await rpc.request('approval.pending', { session_id: chip.sessionId })
  assert(before.approvals.some(item => item.request_id === chip.requestId), 'positive queue control differs from resolved state')
  const started = Date.now()
  const answer = await rpc.request('approval.respond', { session_id: chip.sessionId, request_id: chip.requestId, choice: 'deny' })
  assert.equal(answer.resolved, 1)
  await expect(overlay.getByRole('alertdialog')).toHaveCount(0, { timeout: 2_000 })
  const clearedMs = Date.now() - started
  assert(clearedMs <= 2_000, `chip cleared in ${clearedMs} ms`)
  await overlay.screenshot({ path: path.join(repo, 'handoffs/realpath2-approval-cleared.png') })
  const after = await rpc.request('approval.pending', { session_id: chip.sessionId })
  assert(!after.approvals.some(item => item.request_id === chip.requestId), 'negative queue control')
  await overlay.waitForTimeout(500)
  const appAnswers = await main.evaluate(() => window.__realpath2SentAnswers.length)
  assert.equal(appAnswers, 0, 'pet/main renderer sent no second approval.respond')
  output.check3 = 'PASS'
  output.approval = { requestId: chip.requestId, sessionId: chip.sessionId, resolved: answer.resolved, clearedMs, appAnswers, pendingBefore: before.approvals.length, pendingAfter: after.approvals.length }
} catch (error) {
  output.error = String(error)
  console.error(error)
} finally {
  rpc?.close()
  await browser?.close()
  fs.writeFileSync(path.join(repo, 'handoffs/realpath2-live.json'), `${JSON.stringify(output, null, 2)}\n`)
}
if (output.check3 !== 'PASS' || output.check5 !== 'PASS') process.exitCode = 1
