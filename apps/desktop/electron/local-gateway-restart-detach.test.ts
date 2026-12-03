import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'

import { expect, test } from 'vitest'

import { runGatewayEnsure, runGatewayOwnerRestart } from './local-gateway'

// A real bounded client against a fake `hermes`: `new` knows the guard; `old` predates it and
// rejects it the way argparse does. Each run appends its argv, so the test reads what was executed.
async function fakeHermes(kind: 'new' | 'old') {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'gw-detach-'))
  const calls = path.join(dir, 'calls')

  const reject = kind === 'old'
    ? 'case " $* " in *" --expected-owner "*) echo "hermes: error: unrecognized arguments: --expected-owner 321 12345" >&2; exit 2;; esac\n'
    : ''

  const bin = path.join(dir, 'hermes')
  await fs.writeFile(bin, `#!/bin/sh\necho "$*" >> "${calls}"\n${reject}echo "✓ restarted"\n`, { mode: 0o755 })
  const run = (args: string[]) => runGatewayEnsure({ command: bin, args, env: {}, shell: false }, dir, dir, {}, { timeoutMs: 5000, label: 'hermes gateway restart' })

  return { run, calls: async () => (await fs.readFile(calls, 'utf8')).trim().split('\n') }
}

test.skipIf(process.platform === 'win32')('a stale-owner restart asks for a detached replacement', async () => {
  const hermes = await fakeHermes('new')
  const result = await runGatewayOwnerRestart(hermes.run, 'work', { pid: 321, start_time: 12345 })

  expect(result.code).toBe(0)
  expect(await hermes.calls()).toEqual(['--profile work gateway restart --detach --expected-owner 321 12345'])
})

test.skipIf(process.platform === 'win32')('a runtime that predates the owner guard receives no fallback restart', async () => {
  const hermes = await fakeHermes('old')
  const result = await runGatewayOwnerRestart(hermes.run, 'default', { pid: 321, start_time: 12345 })

  expect(result.code).toBe(2)
  expect(await hermes.calls()).toEqual(['--profile default gateway restart --detach --expected-owner 321 12345'])
})
