import assert from 'node:assert/strict'
import { test } from 'node:test'
import { setImmediate } from 'node:timers/promises'

import { createDesktopLogWriter } from './desktop-log-writer.ts'

const never = new Promise<never>(() => {})
const missing = async () => {
  throw new Error('No live log')
}

for (const stall of ['appendFile', 'stat'] as const) {
  test(`a hung ${stall} is timed out and both chunks are written once`, { timeout: 2_000 }, async () => {
    const writes: string[] = []
    const later = Promise.withResolvers<void>()
    let first = true
    const writer = createDesktopLogWriter({
      file: 'desktop.log',
      timeoutMs: 20,
      writeSync: text => {
        writes.push(text)
      },
      io: {
        mkdir: async () => undefined,
        stat: () => {
          if (stall === 'stat' && first) {
            first = false
            return never
          }
          return missing()
        },
        rm: async () => {},
        rename: async () => {},
        appendFile: async (_file, text) => {
          if (stall === 'appendFile' && first) {
            first = false
            return never
          }
          writes.push(String(text))
          if (text === 'later\n') later.resolve()
        }
      }
    })
    writer.enqueue('stuck\n')
    writer.enqueue('later\n')
    await later.promise
    await setImmediate()
    writer.flushSync()
    assert.equal(writes.length, 2)
    assert.match(writes[0], /write timed out\nstuck\n$/)
    assert.equal(writes[1], 'later\n')
  })
}

test('quit flush drains unconfirmed chunks once and stale preparation stops', async () => {
  const mkdir = Promise.withResolvers<undefined>()
  const writes: string[] = []
  const writer = createDesktopLogWriter({
    file: 'desktop.log',
    writeSync: text => {
      writes.push(text)
    },
    io: {
      mkdir: () => mkdir.promise,
      stat: missing,
      rm: async () => {},
      rename: async () => {},
      appendFile: async (_file, text) => {
        writes.push(String(text))
      }
    }
  })
  writer.enqueue('in flight\n')
  writer.enqueue('queued\n')
  writer.flushSync('quit\n')
  mkdir.resolve(undefined)
  await setImmediate()
  writer.flushSync()
  assert.deepEqual(writes, ['in flight\nqueued\nquit\n'])
})

test('the cap drops the oldest chunks and reports how many', async () => {
  const writes: string[] = []
  const writer = createDesktopLogWriter({
    file: 'desktop.log',
    maxPending: 2,
    writeSync: text => {
      writes.push(text)
    },
    io: {
      mkdir: () => never,
      stat: missing,
      rm: async () => {},
      rename: async () => {},
      appendFile: async () => {}
    }
  })
  for (let i = 1; i <= 5; i++) writer.enqueue(`chunk ${i}\n`)
  writer.flushSync()
  assert.equal(writes.length, 1)
  assert.match(writes[0], /dropped 3 pending chunk\(s\).*\nchunk 4\nchunk 5\n$/)
})

test(
  'after both attempts time out, later writes carry the notice and quit recovers the chunk',
  {
    timeout: 2_000
  },
  async () => {
    const writes: string[] = []
    const later = Promise.withResolvers<void>()
    const writer = createDesktopLogWriter({
      file: 'desktop.log',
      timeoutMs: 20,
      writeSync: text => {
        writes.push(text)
      },
      io: {
        mkdir: async () => undefined,
        stat: missing,
        rm: async () => {},
        rename: async () => {},
        appendFile: async (_file, text) => {
          if (String(text).endsWith('stuck\n')) return never
          writes.push(String(text))
          later.resolve()
        }
      }
    })
    writer.enqueue('stuck\n')
    writer.enqueue('later\n')
    await later.promise
    await setImmediate()
    writer.flushSync()
    writer.flushSync()
    assert.equal(writes.length, 2)
    assert.match(writes[0], /write timed out 2 times\nlater\n$/)
    assert.equal(writes[1], 'stuck\n')
  }
)
