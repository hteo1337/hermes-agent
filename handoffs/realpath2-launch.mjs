import { spawn } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const repo = path.resolve(import.meta.dirname, '..')
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'envoy-realpath2-'))
const app = path.join(repo, 'apps/desktop/release/mac-arm64/Envoy Agent.app/Contents/MacOS/Envoy Agent')
const { startMockServer } = await import(path.join(repo, 'tests-js/scripts/mock-server.ts'))
const { writeEnvFile, writeMockProviderConfig } = await import(path.join(repo, 'tests-js/scripts/mock-provider-config.ts'))
const mock = await startMockServer()
const home = path.join(root, 'home')
const userData = path.join(root, 'user-data')
const petDir = path.join(userData, 'pets/probe_pet')
fs.mkdirSync(petDir, { recursive: true })
for (const name of ['pet.json', 'atlas.png']) {
  fs.copyFileSync(path.join(repo, 'handoffs/fixtures/probe_pet', name), path.join(petDir, name))
}
writeMockProviderConfig(home, mock.url, undefined, 'approvals:\n  mode: manual\n')
writeEnvFile(home, undefined, mock.url)
fs.writeFileSync(path.join(repo, 'handoffs/realpath2-root.path'), `${root}\n`)
const log = fs.openSync(path.join(repo, 'handoffs/realpath2-app.log'), 'w')
const child = spawn(app, ['--remote-debugging-port=9225'], {
  cwd: repo,
  env: {
    ...process.env,
    HERMES_HOME: home,
    HERMES_RUNTIME_DIR: path.join(root, 'runtime'),
    HERMES_DESKTOP_USER_DATA_DIR: userData,
    HERMES_DESKTOP_IGNORE_EXISTING: '1'
  },
  stdio: ['ignore', log, log]
})
fs.writeFileSync(path.join(repo, 'handoffs/realpath2-app.pid'), `${child.pid}\n`)
console.log(JSON.stringify({ appPid: child.pid, root, mockPort: mock.port }))
let stopping = false
async function stop() {
  if (stopping) return
  stopping = true
  child.kill('SIGTERM')
  fs.writeFileSync(path.join(repo, 'handoffs/realpath2-mock-prompts.json'), `${JSON.stringify(mock.receivedPrompts, null, 2)}\n`)
  await mock.close()
  process.exit(0)
}
process.on('SIGTERM', () => void stop())
process.on('SIGINT', () => void stop())
child.on('exit', code => {
  fs.writeFileSync(path.join(repo, 'handoffs/realpath2-app.exit'), `${code ?? ''}\n`)
  void stop()
})
