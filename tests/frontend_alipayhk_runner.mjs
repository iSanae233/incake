// B-92: lifecycle helpers for the isolated AlipayHK browser test only.
export async function listenOnRandomPort(server) {
  // Vite 8's server.listen(0) falls back to 5173. Its public httpServer.listen
  // wrapper initializes the environments before calling Node's native listen.
  const http = server.httpServer
  await new Promise((resolve, reject) => {
    const failed = (error) => { http.off('listening', bound); reject(error) }
    const bound = () => { http.off('error', failed); resolve() }
    http.once('error', failed)
    http.once('listening', bound)
    http.listen(0, '127.0.0.1')
  })
  return http.address()
}

export function ownBrowser(browser, signal, failure) {
  let stderr = '', exited = false, spawnError
  let resolveExit
  const exit = new Promise((resolve) => { resolveExit = resolve })
  browser.stderr.on('data', (chunk) => { stderr = (stderr + chunk).slice(-8192) })
  browser.on('error', (error) => {
    spawnError = error
    // A failed spawn has no process and emits close, but never exit.
    if (!browser.pid) { exited = true; resolveExit() }
  })
  browser.once('exit', () => { exited = true; resolveExit() })
  const endpoint = new Promise((resolve, reject) => {
    const finish = (error, url) => {
      clearTimeout(timer)
      browser.stderr.off('data', data)
      browser.off('error', errorEvent)
      browser.off('exit', exitEvent)
      signal.removeEventListener('abort', aborted)
      if (error) reject(error)
      else resolve(url)
    }
    const data = () => {
      const match = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/)
      if (match) finish(null, match[1])
    }
    const errorEvent = (error) => finish(failure('Browser spawn error: ' + error.message, error))
    const exitEvent = (code, sig) => finish(failure(`Browser exited before DevTools endpoint (code=${code}, signal=${sig})`))
    const aborted = () => finish(failure('Browser startup aborted', signal.reason))
    const timer = setTimeout(() => finish(failure('Browser startup timed out after 15000ms')), 15000)
    browser.stderr.on('data', data)
    browser.once('error', errorEvent)
    browser.once('exit', exitEvent)
    signal.addEventListener('abort', aborted, { once: true })
    if (signal.aborted) aborted()
  })
  return {
    endpoint,
    stderr: () => stderr,
    get exited() { return exited },
    async stop(cdp) {
      if (exited) return
      let rejectKill
      const killFailed = new Promise((_, reject) => { rejectKill = reject })
      let killed = false
      const kill = () => {
        if (exited || killed) return
        killed = true
        try {
          if (!browser.kill()) rejectKill(failure('Owned browser kill failed', spawnError))
        } catch (error) { rejectKill(failure('Owned browser kill failed: ' + error.message, error)) }
      }
      // Reuse the 15s browser budget for graceful shutdown, then kill only this
      // ChildProcess. Never treat kill() returning true as an observed exit.
      const timer = setTimeout(kill, 15000)
      signal.addEventListener('abort', kill, { once: true })
      try {
        if (signal.aborted || !cdp) kill()
        else cdp.send('Browser.close').catch(kill)
        await Promise.race([exit, killFailed])
      } finally {
        clearTimeout(timer)
        signal.removeEventListener('abort', kill)
      }
    },
  }
}

export function connectCdp(socket, signal, failure) {
  let sequence = 0, disconnected
  const pending = new Map()
  let resolveOpen, rejectOpen
  const opened = new Promise((resolve, reject) => { resolveOpen = resolve; rejectOpen = reject })
  const disconnect = (reason) => {
    if (disconnected) return
    disconnected = reason
    rejectOpen(failure('WebSocket open: ' + reason))
    for (const { method, reject } of pending.values()) reject(failure(`CDP ${method}: ${reason}`))
    pending.clear()
  }
  const open = () => resolveOpen()
  const close = (event) => disconnect(`WebSocket disconnected (code=${event.code}, reason=${event.reason || 'none'})`)
  const error = (event) => disconnect('WebSocket error: ' + (event.error?.message || event.message || 'transport failure'))
  const abort = () => disconnect('Test deadline/abort: ' + signal.reason)
  const message = ({ data }) => {
    let msg
    try { msg = JSON.parse(data) }
    catch (error) { disconnect('Invalid CDP message: ' + error.message); return }
    const waiter = pending.get(msg.id)
    if (!waiter) return
    pending.delete(msg.id)
    if (msg.error) waiter.reject(failure(`CDP ${waiter.method}: ${JSON.stringify(msg.error)}`))
    else waiter.resolve(msg.result)
  }
  socket.addEventListener('open', open)
  socket.addEventListener('close', close)
  socket.addEventListener('error', error)
  socket.addEventListener('message', message)
  signal.addEventListener('abort', abort, { once: true })
  if (signal.aborted) abort()
  return {
    opened,
    send(method, params = {}, sessionId) {
      if (disconnected || socket.readyState !== 1)
        return Promise.reject(failure(`CDP ${method}: ${disconnected || 'WebSocket is not open'}`))
      return new Promise((resolve, reject) => {
        const id = ++sequence
        pending.set(id, { method, resolve, reject })
        try { socket.send(JSON.stringify({ id, method, params, sessionId })) }
        catch (error) { disconnect('WebSocket send error: ' + error.message) }
      })
    },
    close() {
      disconnect('Transport cleanup')
      signal.removeEventListener('abort', abort)
      socket.removeEventListener('open', open)
      socket.removeEventListener('close', close)
      socket.removeEventListener('error', error)
      socket.removeEventListener('message', message)
      socket.close()
    },
  }
}
