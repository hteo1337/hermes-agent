import WebSocket from 'ws'

/** One independent loopback JSON-RPC client, with the token kept in memory only. */
export async function openBackendRpc(port) {
  const html = await (await fetch(`http://127.0.0.1:${port}/`)).text()
  const match = /window\.__HERMES_SESSION_TOKEN__\s*=\s*("(?:\\.|[^"\\])*")/.exec(html)
  if (!match) throw new Error('backend did not serve a session token')
  const token = JSON.parse(match[1])
  const ws = new WebSocket(`ws://127.0.0.1:${port}/api/ws?token=${encodeURIComponent(token)}`, {
    origin: `http://127.0.0.1:${port}`
  })
  await new Promise((resolve, reject) => {
    ws.once('open', resolve)
    ws.once('error', reject)
  })
  let nextId = 1
  return {
    async request(method, params) {
      const id = `realpath2-${nextId++}`
      const response = new Promise((resolve, reject) => {
        const timeout = setTimeout(() => { ws.off('message', onMessage); reject(new Error(`${method} timed out`)) }, 10000)
        const onMessage = data => {
          let frame
          try { frame = JSON.parse(String(data)) } catch { return }
          if (frame.id !== id) return
          clearTimeout(timeout)
          ws.off('message', onMessage)
          if (frame.error) reject(new Error(`${method}: ${frame.error.code} ${frame.error.message}`))
          else resolve(frame.result)
        }
        ws.on('message', onMessage)
      })
      ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }))
      return response
    },
    close() { ws.close() }
  }
}
