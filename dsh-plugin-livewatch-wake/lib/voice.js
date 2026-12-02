import { setTimeout as delay } from 'node:timers/promises'

const LOCAL_PROVIDER = 'sensevoice-local'

export async function transcribeVoice(ctx, audio, signal) {
  const speech = ctx.get?.('speechToText')
  if (!speech?.resolve || !speech?.transcribe) throw new Error('DSH 桌面版的语音识别服务尚未启用')
  const provider = speech.snapshot?.().providers.find(({ id }) => id === LOCAL_PROVIDER)
  if (!provider) throw new Error('DSH 未注册本地 SenseVoice 识别器')
  const phase = provider.preparation?.phase
  if (phase && phase !== 'standby' && phase !== 'ready') {
    throw new Error('请在 DSH 的语音输入设置中准备好本地 SenseVoice')
  }
  const input = speech.resolve({ audio: Buffer.from(audio, 'base64'), providerId: LOCAL_PROVIDER, language: 'zh' })
  const result = await speech.transcribe(input, AbortSignal.any([signal, AbortSignal.timeout(30_000)]))
  return String(result?.text ?? '').trim().slice(0, 1000)
}

export async function listenForVoice(ctx, callTool, signal) {
  let wait = 1_000
  while (!signal.aborted) {
    try {
      const { text, blocks } = await callTool('watch_claim_voice', {})
      const { clipId, localTranscription } = JSON.parse(text)
      if (localTranscription) return
      if (clipId) {
        const audio = blocks.find((part) => part.type === 'audio' && part.mimeType === 'audio/wav')
        let transcript = ''
        let error = ''
        try {
          if (!audio?.data) throw new Error('LiveWatch 未返回语音片段')
          transcript = await transcribeVoice(ctx, audio.data, signal)
        } catch (cause) {
          error = String(cause.message ?? cause).slice(0, 400)
        }
        if (!signal.aborted) await callTool('watch_submit_voice', { clipId, text: transcript, error })
      }
      wait = 1_000
    } catch {
      wait = 5_000
    }
    await delay(wait, undefined, { signal }).catch(() => {})
  }
}
