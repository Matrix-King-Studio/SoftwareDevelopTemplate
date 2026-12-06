import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { request } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { env } from 'node:process'
import test from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { promisify } from 'node:util'

const run = promisify(execFile)
const image = env.APPTEMPLATE_NGINX_TEST_IMAGE || 'apptemplate-frontend:deployment-test'

test('the frontend Nginx image serves releases, SPA routes and the API proxy', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'apptemplate-nginx-'))
  const frontend = join(directory, 'frontend')
  const assets = join(frontend, 'releases', 'release-123', 'assets')
  const staticFiles = join(directory, 'static')
  const mediaFiles = join(directory, 'media')
  let container
  t.after(async () => {
    try {
      if (container) await run('docker', ['rm', '-f', container])
    } finally {
      await rm(directory, { recursive: true, force: true })
    }
  })

  await Promise.all([
    mkdir(assets, { recursive: true }),
    mkdir(staticFiles, { recursive: true }),
    mkdir(mediaFiles, { recursive: true }),
  ])
  const template = await readFile(
    new URL('../../Deploy/nginx/default.conf.template', import.meta.url),
    'utf8'
  )
  // This additional local server records the exact URI and WebSocket headers
  // forwarded by the production template, without another container dependency.
  const fixture = `${template}\nserver {
    listen 8081;
    location / {
        return 200 "$request_uri|$http_upgrade|$http_connection|$http_x_forwarded_proto";
    }
}\n`
  await Promise.all([
    writeFile(join(frontend, 'index.html'), '<!doctype html><title>fixture entry</title>'),
    writeFile(
      join(frontend, 'releases', 'release-123', 'config.json'),
      '{"releaseId":"release-123"}'
    ),
    writeFile(join(assets, 'entry-AbCd_123.js'), 'export const release = "123"'),
    writeFile(join(staticFiles, 'admin.css'), 'body {}'),
    writeFile(join(mediaFiles, 'avatar.txt'), 'uploaded file'),
    writeFile(join(directory, 'default.conf.template'), fixture),
  ])
  const started = await run('docker', [
    'run',
    '-d',
    '-p',
    '127.0.0.1::8080',
    '-e',
    'API_UPSTREAM=127.0.0.1:8081',
    '-v',
    `${frontend}:/srv/frontend:ro`,
    '-v',
    `${staticFiles}:/srv/backend-static:ro`,
    '-v',
    `${mediaFiles}:/srv/backend-media:ro`,
    '-v',
    `${join(directory, 'default.conf.template')}:/etc/nginx/templates/default.conf.template:ro`,
    image,
  ])
  container = started.stdout.trim()
  const port = await run('docker', ['port', container, '8080/tcp'])
  const baseUrl = `http://${port.stdout.trim()}`
  for (let attempt = 0; ; attempt += 1) {
    try {
      const response = await fetch(baseUrl)
      if (response.ok) break
    } catch {
      // The official entrypoint renders configuration before Nginx starts.
    }
    if (attempt >= 99) {
      const logs = await run('docker', ['logs', container])
      assert.fail(`Nginx failed to start: ${logs.stdout}${logs.stderr}`)
    }
    await delay(100)
  }

  await t.test('root and deep routes use the uncached root entrypoint', async () => {
    for (const path of ['/', '/index.html', '/signup_login', '/nested/page']) {
      const response = await fetch(`${baseUrl}${path}`)
      assert.equal(response.status, 200)
      assert.match(response.headers.get('cache-control'), /no-cache/)
      assert.match(await response.text(), /fixture entry/)
    }
  })
  await t.test('version-bound configuration is not cached', async () => {
    const response = await fetch(`${baseUrl}/releases/release-123/config.json`)
    assert.equal(response.status, 200)
    assert.equal(response.headers.get('cache-control'), 'no-store')
    assert.deepEqual(await response.json(), { releaseId: 'release-123' })
  })
  await t.test('hashed assets are immutable', async () => {
    const response = await fetch(`${baseUrl}/releases/release-123/assets/entry-AbCd_123.js`)
    assert.equal(response.status, 200)
    assert.match(response.headers.get('cache-control'), /max-age=31536000, immutable/)
  })
  await t.test('missing release assets return 404 instead of the SPA entrypoint', async () => {
    for (const path of ['config.json', 'assets/absent-AbCd_123.js', 'absent.svg']) {
      const response = await fetch(`${baseUrl}/releases/missing/${path}`)
      assert.equal(response.status, 404)
      assert.doesNotMatch(await response.text(), /fixture entry/)
      assert.doesNotMatch(response.headers.get('cache-control') || '', /immutable/)
    }
  })
  await t.test('API prefix is removed and query parameters are preserved', async () => {
    const response = await fetch(`${baseUrl}/api/health/?check=1`)
    assert.equal(await response.text(), '/health/?check=1||close|http')
  })
  await t.test('Django admin paths are preserved', async () => {
    const redirect = await fetch(`${baseUrl}/admin`, { redirect: 'manual' })
    assert.equal(redirect.status, 308)
    assert.equal(redirect.headers.get('location'), '/admin/')

    const response = await fetch(`${baseUrl}/admin/login/?next=/admin/`)
    assert.equal(await response.text(), '/admin/login/?next=/admin/||close|http')
  })
  await t.test('the scheme forwarded by a panel Nginx reaches the backend', async () => {
    const response = await fetch(`${baseUrl}/api/health/`, {
      headers: { 'X-Forwarded-Proto': 'https' },
    })
    assert.equal(await response.text(), '/health/||close|https')
  })
  await t.test('WebSocket upgrade headers reach the upstream', async () => {
    const result = await new Promise((resolve, reject) => {
      const outgoing = request(
        `${baseUrl}/api/socket/`,
        { headers: { Upgrade: 'websocket', Connection: 'upgrade' } },
        response => {
          let body = ''
          response.setEncoding('utf8')
          response.on('data', chunk => {
            body += chunk
          })
          response.on('end', () => resolve(body))
        }
      )
      outgoing.on('error', reject)
      outgoing.end()
    })
    assert.equal(result, '/socket/|websocket|upgrade|http')
  })
  await t.test('backend static files and media use their shared directories', async () => {
    assert.equal(await (await fetch(`${baseUrl}/static/admin.css`)).text(), 'body {}')
    const media = await fetch(`${baseUrl}/media/avatar.txt`)
    assert.equal(await media.text(), 'uploaded file')
    assert.equal(media.headers.get('cache-control'), 'no-cache')
    assert.equal((await fetch(`${baseUrl}/media/absent.txt`)).status, 404)
  })
  await t.test('an independent API domain needs no resolvable backend to start Nginx', async () => {
    const result = await run('docker', ['run', '--rm', image, 'nginx', '-t'])
    assert.match(result.stderr, /syntax is ok/)
    assert.match(result.stderr, /test is successful/)
  })
})
