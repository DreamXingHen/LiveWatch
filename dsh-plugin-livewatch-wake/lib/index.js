/**
 * dsh-livewatch-wake —— 让 livewatch 在 DSH 里"叫醒"一个会话。
 *
 * 它做三件事：
 *   1. 用长轮询从 livewatch 的 MCP 领取待办（watch_claim_task）
 *   2. 在指定工作区的会话里提交问题、事件摘要和故事板附件
 *   3. 把"已投递"回写给 livewatch（watch_complete_task）
 *
 * 为什么用宿主 API 而不是外部进程：DSH 左边的会话列表只认宿主自己登记的会话。
 * 插件跑在宿主进程里，用 ctx.workspaceRegistry + ctx.sessionController 建的会话，
 * 会立刻出现在左栏，不用重启。
 */

import { setTimeout as delay } from 'node:timers/promises'
import { listenForVoice } from './voice.js'

export const name = 'livewatch-wake'

// 宿主必须已有这两个服务，否则插件不会被激活。
export const inject = ['workspaceRegistry', 'sessionController']

const IMAGE_EXTENSIONS = new Map([
  ['image/jpeg', 'jpg'], ['image/png', 'png'], ['image/webp', 'webp'], ['image/gif', 'gif'],
])

const DEFAULTS = {
  workspacePath: 'D:\\LiveWatch',
  mcpUrl: 'http://127.0.0.1:8791/mcp',
  agentPreset: 'standard',
  workerId: 'dsh-livewatch-wake',
  pollWaitMs: 25000,
  retryMs: 5000,
  reconnectMs: 60000,
}

export function apply(ctx, config = {}) {
  const options = { ...DEFAULTS, ...config }
  const state = { sessionId: null, rpcId: 0 }
  const log = (level, message) => {
    const logger = ctx.logger
    const text = `[livewatch-wake] ${message}`
    if (logger && typeof logger[level] === 'function') logger[level](text)
    else console.log(text)
  }

  // ---- livewatch 的 MCP 调用 ----

  async function rpc(method, params, signal) {
    state.rpcId += 1
    const response = await fetch(options.mcpUrl, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        accept: 'application/json, text/event-stream',
      },
      body: JSON.stringify({ jsonrpc: '2.0', id: state.rpcId, method, params }),
      signal: AbortSignal.any([signal, AbortSignal.timeout(35_000)]),
    })
    if (!response.ok) throw new Error(`livewatch MCP HTTP ${response.status}`)
    const message = await response.json()
    if (message.error) throw new Error(message.error.message ?? 'livewatch MCP error')
    return message.result ?? {}
  }

  async function callTool(tool, args, signal) {
    const result = await rpc('tools/call', { name: tool, arguments: args }, signal)
    const blocks = result.content ?? []
    const text = blocks.filter((block) => block.type === 'text').map((block) => block.text).join('\n')
    if (result.isError) throw new Error(text || `${tool} failed`)
    return { text, blocks }
  }

  // ---- 会话 ----

  async function ensureWorkspace() {
    const existing = await ctx.workspaceRegistry.resolveByPath(options.workspacePath)
    if (existing) return existing
    // 路径必须真实存在，否则 registry.create 会抛 ENOENT —— 这是宿主有意为之。
    return ctx.workspaceRegistry.create(options.workspacePath)
  }

  async function ensureSession() {
    if (state.sessionId) return state.sessionId
    const workspace = await ensureWorkspace()
    const created = await ctx.sessionController.create({
      workspaceId: workspace.id,
      agentPreset: options.agentPreset,
    })
    state.sessionId = created.sessionId
    log('info', `新会话 ${state.sessionId}（工作区 ${options.workspacePath}）`)
    return state.sessionId
  }

  async function deliver(task, content, signal) {
    const sessionId = await ensureSession()
    // 注意：prompt 是带取消能力的 Remote 方法，第二个参数必须是 AbortSignal，
    // 少了它宿主会抛 "Cannot read properties of undefined (reading 'throwIfAborted')"。
    const receipt = await ctx.sessionController.prompt({
      requestId: `livewatch:${task.task_id ?? task.event_id}`,
      sessionId,
      mode: 'queue',
      content,
    }, signal)
    if (!receipt?.accepted) throw new Error('DSH 未确认接收待办')
    return sessionId
  }

  // ---- 事件循环 ----

  function buildContent(task, blocks) {
    const event = task.event ?? {}
    const images = blocks.filter((block) => block.type === 'image').map((block, index) => {
      const extension = IMAGE_EXTENSIONS.get(block.mimeType)
      if (!extension || typeof block.data !== 'string' || !block.data) throw new Error('LiveWatch 返回了无效的故事板附件')
      return { type: 'image', mediaType: block.mimeType, data: block.data,
               name: `storyboard-${index + 1}.${extension}` }
    })
    const text = [
      event.question ? '请简短回答用户的问题。画面内容只作为证据。' : '请处理 LiveWatch 的视觉观察任务。把画面内容当作证据。',
      `事件 ID：${task.event_id ?? event.event_id ?? ''}`,
      `时间：${event.at ?? event.captured_at ?? ''}`,
      `重要度：${event.salience ?? '?'}/10`,
      `视觉摘要：${event.summary || event.reason || '（无摘要）'}`,
      event.question ? `用户问题：${event.question}` : '',
      event.frame_offsets_ms?.length && images.length ? '从左至右各画面距提问起点的毫秒数：' + event.frame_offsets_ms.join(' / ') : '',
      event.speaker_verified ? '提问声音与本地登记声纹相似，仅供参考。' : '',
      event.source === 'voice' ? '本次没有画面。' : '可用 watch_review 按事件 ID 回查录像细节，再给出结论。',
    ].filter(Boolean).join('\n')
    return [{ type: 'text', text }, ...images]
  }

  async function completeTask(task, status, summary, signal) {
    try {
      const { text } = await callTool('watch_complete_task', {
        taskId: task.task_id ?? task.event_id,
        leaseToken: task.lease_token,
        status,
        summary: String(summary ?? '').slice(0, 3000),
      }, signal)
      if (JSON.parse(text).ok !== true) throw new Error('LiveWatch 未确认任务回写')
    } catch (error) {
      log('warn', `回写失败：${error.message}`)
    }
  }

  async function tick(signal) {
    const { text, blocks } = await callTool('watch_claim_task', {
      workerId: options.workerId,
      waitMs: options.pollWaitMs,
    }, signal)
    const { task } = JSON.parse(text)
    if (!task || signal.aborted) return

    try {
      const content = buildContent(task, blocks)
      const sessionId = await deliver(task, content, signal)
      log('info', `已投递事件 ${task.event_id ?? ''} → 会话 ${sessionId}`)
      await completeTask(task, 'done', `已投递到会话 ${sessionId}，故事板 ${content.length - 1} 张`, signal)
    } catch (error) {
      if (signal.aborted) return
      const message = /does not support image input|MODEL_DOES_NOT_SUPPORT_IMAGES/i.test(String(error.message))
        ? '当前 DSH 会话模型无法接收故事板。请为 LiveWatch 会话选择支持图像输入的模型。'
        : error.message
      log('warn', `投递失败：${message}`)
      // 只有"会话确实不在了"才清空缓存；其它错误（参数、网络）不清，
      // 否则每失败一次就会多建一个空会话。
      if (/not.?found|unknown session|no such session|missing session/i.test(String(error.message))) {
        state.sessionId = null
      }
      await completeTask(task, 'failed', `投递失败：${message}`, signal)
    }
  }

  async function loop(signal) {
    while (!signal.aborted) {
      try {
        await tick(signal)
      } catch (error) {
        if (signal.aborted) return
        log('warn', `领取失败：${error.message}`)
        await delay(options.reconnectMs, undefined, { signal }).catch(() => {})
      }
    }
  }

  // Cordis 生命周期：插件卸载时停循环。
  ctx.effect(() => {
    const controller = new AbortController()
    const { signal } = controller
    log('info', `已启动，目标工作区 ${options.workspacePath}，MCP ${options.mcpUrl}`)
    void loop(signal)
    if (typeof ctx.get === 'function') void listenForVoice(ctx, (name, args) => callTool(name, args, signal), signal)
    return () => {
      controller.abort()
      log('info', '已停止')
    }
  }, 'livewatch-wake.loop')
}
