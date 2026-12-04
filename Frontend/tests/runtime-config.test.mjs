import assert from 'node:assert/strict'
import test from 'node:test'
import {
  getRuntimeConfig,
  initializeRuntimeConfig,
  loadRuntimeConfig,
} from '../src/config/runtime.ts'

const config = {
  apiBaseUrl: 'https://api.example.com/',
  releaseId: 'release-123',
  appVersion: 'commit-123',
}

const production = {
  development: false,
  configUrl: '/releases/release-123/config.json',
  releaseId: 'release-123',
}

test('API modules cannot read configuration before startup loads it', () => {
  assert.throws(() => getRuntimeConfig(), /尚未加载/)
})

test('development without deployment metadata uses the Vite API configuration', async () => {
  const result = await loadRuntimeConfig({
    development: true,
    apiBaseUrl: '/api',
    fetchConfig: () => assert.fail('development must not fetch deployment configuration'),
  })
  assert.deepEqual(result, {
    apiBaseUrl: '/api',
    releaseId: 'development',
    appVersion: 'development',
  })
})

test('production requires both deployment metadata fields', async () => {
  for (const metadata of [
    {},
    { configUrl: production.configUrl },
    { releaseId: config.releaseId },
  ]) {
    await assert.rejects(loadRuntimeConfig({ development: false, ...metadata }), /缺少发布配置/)
  }
})

test('partial metadata in development also fails instead of hiding a deployment error', async () => {
  await assert.rejects(
    loadRuntimeConfig({ development: true, configUrl: production.configUrl }),
    /缺少发布配置/
  )
})

test('published configuration is fetched without cache, validated and shared with API modules', async () => {
  const result = await initializeRuntimeConfig({
    ...production,
    fetchConfig: async (url, options) => {
      assert.equal(url, production.configUrl)
      assert.equal(options.cache, 'no-store')
      assert.equal(options.credentials, 'omit')
      assert.ok(options.signal instanceof AbortSignal)
      return new Response(JSON.stringify(config))
    },
  })
  assert.equal(result.apiBaseUrl, 'https://api.example.com')
  assert.equal(getRuntimeConfig(), result)
  assert.ok(Object.isFrozen(result))
})

test('configuration URL must belong to the entrypoint release', async () => {
  for (const configUrl of [
    '/config.json',
    '/releases/another-release/config.json',
    'javascript:alert(1)',
    '//other.example.com/releases/release-123/config.json',
    '/releases/release-123/config.json?version=old',
  ]) {
    await assert.rejects(
      loadRuntimeConfig({
        ...production,
        configUrl,
        fetchConfig: () => assert.fail('invalid metadata must fail before a request'),
      }),
      /配置地址/
    )
  }
})

test('absolute version-bound configuration URL is supported', async () => {
  const result = await loadRuntimeConfig({
    ...production,
    configUrl: `https://cdn.example.com${production.configUrl}`,
    fetchConfig: async () => new Response(JSON.stringify(config)),
  })
  assert.equal(result.releaseId, config.releaseId)
})

test('failed request, invalid JSON or a different release prevents startup', async () => {
  await assert.rejects(
    loadRuntimeConfig({
      ...production,
      fetchConfig: async () => new Response('', { status: 404 }),
    }),
    /HTTP 404/
  )
  await assert.rejects(
    loadRuntimeConfig({
      ...production,
      fetchConfig: async () => new Response('<html>SPA fallback'),
    }),
    /有效的 JSON/
  )
  await assert.rejects(
    loadRuntimeConfig({
      ...production,
      fetchConfig: async () =>
        new Response(JSON.stringify({ ...config, releaseId: 'wrong-version' })),
    }),
    /版本不匹配/
  )
  await assert.rejects(
    loadRuntimeConfig({
      ...production,
      fetchConfig: async () => {
        throw new Error('network unavailable')
      },
    }),
    /无法加载发布配置/
  )
})

test('invalid public configuration is rejected rather than falling back to build-time values', async () => {
  for (const value of [
    null,
    [],
    {},
    { ...config, appVersion: '' },
    { ...config, apiBaseUrl: '//api.example.com' },
    { ...config, apiBaseUrl: 'javascript:alert(1)' },
    { ...config, apiBaseUrl: 'https://user:password@api.example.com' },
    { ...config, apiBaseUrl: 'https://api.example.com?token=secret' },
    { ...config, apiBaseUrl: '/relative-url' },
  ]) {
    await assert.rejects(
      loadRuntimeConfig({
        ...production,
        apiBaseUrl: '/api',
        fetchConfig: async () => new Response(JSON.stringify(value)),
      }),
      /配置|API|版本/
    )
  }
})

test('same-domain API configuration remains rooted at /api on a deep SPA route', async () => {
  const result = await loadRuntimeConfig({
    ...production,
    fetchConfig: async () => new Response(JSON.stringify({ ...config, apiBaseUrl: '/api/' })),
  })
  assert.equal(result.apiBaseUrl, '/api')
})
