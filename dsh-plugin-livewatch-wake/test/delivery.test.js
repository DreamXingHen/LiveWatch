import assert from 'node:assert/strict'
import { test } from 'node:test'

import { apply } from '../lib/index.js'
import { listenForVoice } from '../lib/voice.js'

test('the DSH session receives the MCP storyboard as a native image', async (t) => {
  let stop
  const question = '刚才弹出的提示是什么？'
  let delivered
  let completion
  const finished = new Promise((resolve) => { completion = resolve })
  t.mock.method(globalThis, 'fetch', async (_url, options) => {
    const { params } = JSON.parse(options.body)
    const result = (content) => ({ ok: true, json: async () => ({ result: { content } }) })
    if (params.name === 'watch_claim_task') {
      return result([
        { type: 'text', text: JSON.stringify({ task: { task_id: 'event-1', lease_token: 'lease', event: { question } } }) },
        { type: 'image', mimeType: 'image/jpeg', data: '/9j/2Q==' },
      ])
    }
    stop()
    completion(params.arguments)
    return result([{ type: 'text', text: '{"ok":true}' }])
  })
  apply({
    logger: { info() {}, warn() {} },
    workspaceRegistry: { resolveByPath: async () => ({ id: 'workspace' }) },
    sessionController: {
      create: async () => ({ sessionId: 'session' }),
      prompt: async (message) => { delivered = message; return { accepted: true } },
    },
    effect(callback) { stop = callback() },
  })
  const outcome = await finished
  assert.equal(outcome.status, 'done')
  assert.equal(delivered.sessionId, 'session')
  assert.match(delivered.content[0].text, /刚才弹出的提示是什么/)
  assert.deepEqual(delivered.content[1], { type: 'image', mediaType: 'image/jpeg', data: '/9j/2Q==', name: 'storyboard-1.jpg' })
})

test('voice recognition uses the local provider and returns the text with the clip ID', async () => {
  const controller = new AbortController()
  const audio = Buffer.from('synthetic wav bytes')
  const ctx = {
    get(name) {
      assert.equal(name, 'speechToText')
      return {
        snapshot: () => ({ selection: { providerId: 'cloud' }, providers: [{ id: 'sensevoice-local' }] }),
        resolve(input) {
          assert.equal(input.providerId, 'sensevoice-local')
          assert.deepEqual(input.audio, audio)
          return input
        },
        transcribe: async () => ({ text: '小助手，帮我看看' }),
      }
    },
  }
  let submission
  await listenForVoice(ctx, async (name, args) => {
    if (name === 'watch_claim_voice') return {
      text: '{"clipId":"clip"}', blocks: [{ type: 'audio', mimeType: 'audio/wav', data: audio.toString('base64') }],
    }
    assert.equal(name, 'watch_submit_voice')
    submission = args
    controller.abort()
  }, controller.signal)
  assert.deepEqual(submission, { clipId: 'clip', text: '小助手，帮我看看', error: '' })
})

test('the bridge stops polling audio when LiveWatch has local transcription', async () => {
  const controller = new AbortController()
  let calls = 0
  await listenForVoice({}, async (name) => {
    assert.equal(name, 'watch_claim_voice')
    calls += 1
    if (calls > 1) controller.abort()
    return { text: '{"clipId":null,"localTranscription":true}', blocks: [] }
  }, controller.signal)
  assert.equal(calls, 1)
})
