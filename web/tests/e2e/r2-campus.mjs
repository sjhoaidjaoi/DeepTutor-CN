// Real Next + FastAPI on loopback, deterministic turn engine. No persisted credentials.
import { chromium, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'

import { spawn } from 'node:child_process'
import https from 'node:https'
import http from 'node:http'
import net from 'node:net'

const { site, password, samples, bobSamples, tls, port, backend } = JSON.parse(readFileSync(0, 'utf8'))
// Terminate HTTPS locally so Secure cookies and the exact campus WS origin are exercised.
const proxy = https.createServer(tls, (req, res) => {
  const upstream = http.request(
    {
      host: '127.0.0.1',
      port,
      path: req.url,
      method: req.method,
      headers: { ...req.headers, 'x-forwarded-proto': 'https' },
    },
    response => {
      res.writeHead(response.statusCode, response.headers)
      response.pipe(res)
      res.on('close', () => response.destroy())
    }
  )
  upstream.on('error', () => res.destroy())
  req.pipe(upstream)
})
proxy.on('upgrade', (req, socket, head) => {
  const target = net.connect(backend, '127.0.0.1', () => {
    target.write('GET ' + req.url + ' HTTP/1.1\r\n')
    for (const [key, value] of Object.entries(req.headers))
      target.write(key + ': ' + value + '\r\n')
    target.write('\r\n')
    target.write(head)
    target.pipe(socket).pipe(target)
  })
  socket.on('error', () => target.destroy())
  target.on('error', () => socket.destroy())
  socket.on('close', () => target.destroy())
})
await new Promise(resolve => proxy.listen(Number(new URL(site).port), '127.0.0.1', resolve))
const browser = await chromium.launch({ channel: 'msedge', headless: true })
async function login(page, name) {
  const ready = page.waitForResponse(
    r => new URL(r.url()).pathname.includes('knowledge-bases') && r.ok(),
    { timeout: 30000 }
  )
  await page.goto(site + '/login')
  await page.locator('#username').fill(name)
  await page.locator('#password').fill(password)
  await page.locator('form button[type=submit]').click()
  await page.waitForURL(/\/chat/, { waitUntil: 'domcontentloaded', timeout: 15000 })
  await ready
  await expect(page.locator('.dt-composer-surface')).toContainText(/offline/i, { timeout: 15000 })
}
async function open(name, viewport) {
  const ctx = await browser.newContext({ viewport, ignoreHTTPSErrors: true })
  await ctx.route('**/*', route =>
    new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort()
  )
  const page = await ctx.newPage()
  page.on('websocket', ws => console.log('socket', new URL(ws.url()).pathname))
  page.on('response', r => {
    if (r.status() >= 400) console.log('response', r.status(), new URL(r.url()).pathname)
  })
  page.on('pageerror', e => console.log('page error', e.message.slice(0, 120)))
  page.on('websocket', ws =>
    ws.on('framereceived', ({ payload }) => {
      try {
        const frame = JSON.parse(payload)
        if (frame.type === 'error') console.log('WS error', frame.content?.slice(0, 180))
      } catch {}
    })
  )
  await login(page, name)
  return page
}
const composer = page => page.locator('.dt-composer-surface textarea:visible').last()
async function send(page, prompt) {
  const box = composer(page)
  await expect(box).toBeVisible({ timeout: 20000 })
  await expect(page.locator('.dt-composer-surface')).toContainText(/offline/i, { timeout: 15000 })
  await box.fill(prompt)
  const submit = page
    .locator('.dt-composer-surface')
    .getByRole('button', { name: /^发送$|^send$/i })
    .last()
  await expect(submit).toBeEnabled()
  await submit.click()
  await expect(box).toHaveValue('', { timeout: 3000 })
}
async function request(page, url, method = 'GET', samples = null, name = 'r2docs') {
  return page.evaluate(
    async ({ url, method, samples, name }) => {
      let body
      if (samples) {
        body = new FormData()
        body.append('name', name)
        body.append('rag_provider', 'llamaindex')
        for (const [ext, data] of Object.entries(samples)) {
          const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0))
          body.append('files', new File([bytes], 'study.' + ext))
        }
      }
      const response = await fetch(url, { method, body })
      return { status: response.status, ok: response.ok, text: await response.text() }
    },
    { url, method, samples, name }
  )
}
let a
try {
  let b
  if (process.env.R2_RECOVERY_ONLY) {
    b = await open('bob', { width: 1280, height: 900 })
  } else {
    a = await open('alice', { width: 1440, height: 900 })
    await expect(a.locator('html')).toHaveAttribute('lang', /^zh(?:-CN)?$/)
    await a.reload({ waitUntil: 'domcontentloaded' })
    expect(JSON.parse((await request(a, '/api/auth/status')).text).authenticated).toBe(true)
    expect((await request(a, '/api/auth/logout', 'POST')).ok).toBe(true)
    const loggedOut = await a.context().newPage()
    await a.close()
    a = loggedOut
    await a.goto(site + '/chat')
    await a.waitForURL(/\/login/)
    a.on('websocket', ws => console.log('socket', new URL(ws.url()).pathname))
    a.on('pageerror', e => console.log('error', e.message.slice(0, 150)))
    a.on('response', r => {
      if (r.status() >= 400 || r.url().includes('knowledge'))
        console.log(r.status(), new URL(r.url()).pathname)
    })
    await login(a, 'alice')
    console.log('PASS 1 login refresh logout relogin')
    await send(a, 'R2 hold')
    await expect(a.getByText('R2stream', { exact: true }).first()).toBeVisible({ timeout: 20000 })
    const stop = a.getByRole('button', { name: /停止生成|停止回答|Stop generating|取消生成/i }).last()
    await stop.click({ timeout: 6000 })
    await expect(stop).toHaveCount(0)
    await send(a, 'R2 next')
    await expect(a.getByText('R2stream complete', { exact: true }).first()).toBeVisible({
      timeout: 15000,
    })
    await a.reload()
    await expect(a.getByText('R2stream complete', { exact: true }).first()).toBeVisible({
      timeout: 15000,
    })
    const session = new URL(a.url()).pathname.split('/').pop()
    expect(session).not.toBe('chat')
    console.log('PASS 2 streaming cancellation followup reload')
    const kb = site + '/api/knowledge-bases/r2docs'
    const res = await request(a, '/api/knowledge-bases', 'POST', samples)
    expect(res.ok, res.text.slice(0, 200)).toBe(true)
    for (const ext of ['pdf', 'docx']) {
      const preview = await request(a, kb + '/file-preview-text/study.' + ext)
      expect(preview.text).toContain('USER_A_PRIVATE_R2')
    }
    await send(a, 'R2search')
    const citation = a.getByRole('link', { name: 'R2Citation' }).last()
    await expect(citation).toBeVisible({ timeout: 45000 })
    const href = new URL(await citation.getAttribute('href'), site)
    expect(href.origin).toBe(site)
    const source = await a.context().newPage()
    await source.goto(href.href)
    await expect(source.locator('body')).toContainText('USER_A_PRIVATE_R2')
    console.log('PASS 3 PDF DOCX preview local index retrieval citation')
    b = await open('bob', { width: 390, height: 844 })
    for (const url of [site + '/api/sessions/' + session, kb, kb + '/files/study.pdf', href.href]) {
      expect((await request(a, url)).ok).toBe(true)
      expect([403, 404]).toContain((await request(b, url)).status)
    }
    const box = composer(b)
    await expect(box).toBeInViewport({ timeout: 15000 })
    await box.click()
    await box.fill('R2 mobile')
    await expect(box).toHaveValue('R2 mobile')
    const button = b
      .locator('.dt-composer-surface')
      .getByRole('button', { name: /发送|^send$/i })
      .last()
    await expect(button).toBeInViewport()
    await button.click()
    await expect(b.getByText('R2stream complete', { exact: true }).first()).toBeVisible({
      timeout: 15000,
    })
    console.log('PASS 6 mobile 390x844 input and send')
    const ownSession = new URL(b.url()).pathname.split('/').pop()
    expect(ownSession).not.toBe('chat')
    const bobKB = site + '/api/knowledge-bases/r2bob'
    expect((await request(b, '/api/knowledge-bases', 'POST', bobSamples, 'r2bob')).ok).toBe(true)
    const original = bobKB + '/file-preview-text/study.pdf'
    expect((await request(b, original)).text).toContain('USER_B_PRIVATE_R2')
    for (const url of [site + '/api/sessions/' + ownSession, bobKB, bobKB + '/files/study.pdf', original]) {
      expect((await request(b, url)).ok).toBe(true)
      expect([403, 404]).toContain((await request(a, url)).status)
    }
    console.log('PASS 4 bilateral session file KB citation source denial')
    console.log('R2 revoke')
    await expect
      .poll(async () => (await request(source, site + '/api/notebooks')).status, { timeout: 15000 })
      .toBe(401)
    const revoked = await a.context().newPage()
    await revoked.goto(site + '/chat')
    await revoked.reload()
    await revoked.waitForURL(/\/login/)
    console.log('PASS 5 revoked session')
    await a.context().close()
    a = undefined
  }
  if (process.env.F1_LOG && !process.env.R2_RECOVERY_ONLY) {
    await b.setViewportSize({ width: 1280, height: 900 })
    await b.goto(site + '/settings/general')
    const select = b.getByLabel(/^(界面语言|Interface language)$/)
    for (const code of ['en', 'zh']) {
      await select.selectOption(code)
      await b.getByRole('button', { name: /^(应用更改|Apply changes)$/ }).click()
      await expect(b.locator('html')).toHaveAttribute('lang', new RegExp('^' + code))
      await expect(b.getByLabel(code === 'en' ? 'Interface language' : '界面语言', { exact: true })).toHaveValue(code)
      await b.screenshot({ path: process.env.F1_LOG + '-' + code + '.png' })
      console.log('PASS UI language', code)
    }
  }
  const lang = await b.evaluate(
    async () =>
      (
        await fetch('/api/settings/language', {
          method: 'PUT',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ language: 'en' }),
        })
      ).status
  )
  expect(lang).toBe(200)
  await b.context().close()
  const runner = spawn(
    process.execPath,
    [
      'node_modules/@playwright/test/cli.js',
      'test',
      '--project=critical-turns',
      '--workers=1',
      ...(process.env.R2_RECOVERY_ONLY
        ? ['-g', 'recovers without', '--repeat-each=' + process.env.R2_RECOVERY_ONLY]
        : []),
      '--reporter=list',
      '--output=' + process.env.TEMP + '/pw',
    ],
    {
      stdio: 'inherit',
      env: {
        ...process.env,
        WEB_BASE_URL: site,
        DEEPTUTOR_TURN_E2E_FIXTURE: '1',
        R2_LOGIN: password,
      },
    }
  )
  expect(await new Promise(resolve => runner.once('exit', resolve))).toBe(0)
} catch (error) {
  if (a)
    console.log(
      'State',
      a.url(),
      (await a.locator('body').innerText()).slice(-550),
      await a
        .locator('.dt-composer-surface button')
        .evaluateAll(els => els.map(e => e.getAttribute('aria-label')))
    )
  throw error
} finally {
  await browser.close()
  proxy.close()
  proxy.closeAllConnections()
}
