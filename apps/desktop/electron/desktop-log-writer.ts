import fs from 'node:fs'
import path from 'node:path'

import { formatDesktopLogLine, formatLogStamp } from './desktop-log-line.ts'
import { planLogRotation } from './log-rotation.ts'

const WRITE_TIMEOUT_MS = 3_000
const MAX_PENDING_CHUNKS = 64
const MAX_PENDING_CHARS = 4 * 1024 * 1024
// A timed-out filesystem call may still retain its payload and a libuv worker.
const MAX_OUTSTANDING_WRITES = 8

interface Chunk {
  text: string
  attempts: number
  ready: boolean
}

interface Options {
  file: string
  writeSync: (text: string) => void
  io?: Pick<typeof fs.promises, 'mkdir' | 'stat' | 'rm' | 'rename' | 'appendFile'>
  timeoutMs?: number
  maxPending?: number
}

function notice(message: string) {
  return `${formatDesktopLogLine(`[desktop.log] ${message}`, formatLogStamp(new Date()))}\n`
}

export function createDesktopLogWriter({
  file,
  writeSync,
  io = fs.promises,
  timeoutMs = WRITE_TIMEOUT_MS,
  maxPending = MAX_PENDING_CHUNKS
}: Options) {
  const dir = path.dirname(file)
  const pending: Chunk[] = []
  let pendingChars = 0
  let dropped = 0
  let timeouts = 0
  let outstanding = 0
  let active: { chunk: Chunk; timer: ReturnType<typeof setTimeout> } | undefined

  function remove(chunk: Chunk) {
    pending.splice(pending.indexOf(chunk), 1)
    pendingChars -= chunk.text.length
  }

  function cancelActive() {
    if (active) {clearTimeout(active.timer)}
    active = undefined
  }

  function diagnostics(dropCount: number, timeoutCount: number) {
    const timeoutNotice = timeoutCount === 1 ? 'write timed out' : `write timed out ${timeoutCount} times`

    return (
      (timeoutCount ? notice(timeoutNotice) : '') +
      (dropCount ? notice(`dropped ${dropCount} pending chunk(s) at the queue limit`) : '')
    )
  }

  async function rotate(isCurrent: () => boolean) {
    let size: number

    try {
      size = (await io.stat(file)).size
    } catch {
      return
    }

    for (const [op, src, dst] of planLogRotation(size, file)) {
      if (!isCurrent()) {return}

      try {
        if (op === 'rm') {await io.rm(src, { force: true })}
        else {await io.rename(src, dst)}
      } catch {
        // Rotation is best effort.
      }
    }
  }

  async function write(text: string, isCurrent: () => boolean) {
    await io.mkdir(dir, { recursive: true })

    if (!isCurrent()) {return false}
    await rotate(isCurrent)

    if (!isCurrent()) {return false}
    await io.appendFile(file, text)

    return true
  }

  function drain() {
    if (active || outstanding >= MAX_OUTSTANDING_WRITES) {return}
    const chunk = pending.find(item => item.ready)

    if (!chunk) {return}

    chunk.attempts++
    const dropCount = dropped
    const timeoutCount = timeouts
    const attempt = { chunk, timer: setTimeout(onTimeout, timeoutMs) }
    const isCurrent = () => active === attempt
    active = attempt
    outstanding++
    void write(diagnostics(dropCount, timeoutCount) + chunk.text, isCurrent)
      .then(
        written => {
          if (!written || !pending.includes(chunk)) {return}

          if (isCurrent()) {
            dropped -= dropCount
            timeouts -= timeoutCount
          }

          // A late success can still save a quit write or a retry in preparation.
          if (active?.chunk === chunk) {cancelActive()}
          remove(chunk)
        },
        () => {
          if (isCurrent()) {chunk.ready = false}
        }
      )
      .finally(() => {
        outstanding--

        if (isCurrent()) {cancelActive()}
        drain()
      })

    function onTimeout() {
      cancelActive()
      timeouts++
      // Retry once asynchronously to keep filesystem I/O off the main thread.
      // An append already submitted to the OS can finish late and duplicate
      // the retry or quit write. Recovering the line is worth that possibility.
      chunk.ready = chunk.attempts < 2
      drain()
    }
  }

  function enqueue(text: string) {
    pending.push({ text, attempts: 0, ready: true })
    pendingChars += text.length

    while (pending.length > maxPending || pendingChars > MAX_PENDING_CHARS) {
      const oldest = pending[0]

      if (active?.chunk === oldest) {cancelActive()}
      dropped++
      remove(oldest)
    }

    drain()
  }

  function flushSync(buffer = '') {
    cancelActive()

    if (!pending.length && !buffer && !dropped && !timeouts) {return}

    try {
      writeSync(diagnostics(dropped, timeouts) + pending.map(chunk => chunk.text).join('') + buffer)
      pending.length = 0
      pendingChars = 0
      dropped = 0
      timeouts = 0
    } catch {
      // Keep the unwritten data for a later flush, subject to the same cap.
      if (buffer) {enqueue(buffer)}
    }
  }

  return { enqueue, flushSync }
}
