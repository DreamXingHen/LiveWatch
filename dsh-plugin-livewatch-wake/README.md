# dsh-livewatch-wake

livewatch 的唤醒桥（DSH 插件）。

## 它解决什么

livewatch 想让 agent 帮忙看画面时，需要在一个**独立会话**里叫醒它。
问题是：DSH 左边的会话列表只认宿主自己登记的会话，外面的程序建的会话进不去。

这个插件跑在 DSH 宿主进程里，用宿主自己的接口建会话，所以会话会**直接出现在左栏**，能点进去、能接着聊。

## 它做什么

循环三件事：

1. 长轮询 livewatch 的 MCP，领取待办（`watch_claim_task`）
2. 在指定工作区内创建或复用会话，把事件摘要、用户问题和故事板作为 DSH 原生消息投递
3. 回写结果（`watch_complete_task`）

语音提问由 LiveWatch 在本机转录，再进入同一个待办队列。先在 LiveWatch 的「环境与模型」点击「自动创建 .venv」，按[环境说明](../setup/README.md)另外放入唤醒和转录模型。插件不负责安装依赖或模型。新版 LiveWatch 会通知插件结束兼容旧版的音频领取循环。

## 双机语音和画面

在 LiveWatch 的「语音」页选择音源、唤醒词和声纹。在「Agent」页核对接口地址。开启「仅测试语音」时，插件不会收到语音问题。选择「视频小模型 → 本地陪伴」或「安静」后，普通画面不会自动传入会话。主动提问仍可进入会话。

有画面时，语音任务可能包含一张按时间从左到右排列的拼图。消息给出距提问起点的毫秒偏移，负数表示更早。没有画面时发送纯文字。声纹通过只表示声音相似，不能作为身份授权。上传的是问题文本、相关画面和比对状态，声纹向量保存在 LiveWatch 本机。插件回写的是投递结果，实际回答在 DSH 会话中查看。

更新插件源码后，按下方安装方式刷新插件并重新加载。详见[双机配置](../docs/TWO_PC.md)和[配置项](../docs/SETTINGS.md)。

## 配置

装进 profile 后，在 `cordis.patch.yml` 里配置：

```yaml
- insert:
    - id: livewatch-wake
      name: dsh-livewatch-wake
      config:
        workspacePath: 'D:\LiveWatch'
        mcpUrl: http://127.0.0.1:8791/mcp
        agentPreset: standard
```

| 键 | 默认 | 说明 |
|---|---|---|
| `workspacePath` | `D:\LiveWatch` | 会话放在哪个工作区；目录必须真实存在 |
| `mcpUrl` | `http://127.0.0.1:8791/mcp` | livewatch 的 MCP 地址 |
| `agentPreset` | `standard` | 新会话用哪套 agent 预设 |
| `workerId` | `dsh-livewatch-wake` | 领取待办时的 worker 标识 |
| `pollWaitMs` | `25000` | 长轮询阻塞时长 |
| `reconnectMs` | `60000` | 连不上 livewatch 时的重试间隔 |

## 用的宿主接口

- `ctx.workspaceRegistry.resolveByPath(path)` / `.create(path)`
- `ctx.sessionController.create({ workspaceId, agentPreset })`
- `ctx.sessionController.prompt({ requestId, sessionId, mode: 'queue', content })`
- 兼容旧版 LiveWatch 时使用桌面版 `speechToText`，指定 `sensevoice-local` 识别器

## 已知限制

- 会话的**权限**由 DSH 的默认权限设置决定（建会话时不能单独指定）。想让它只读，先把默认改成「仅可查看」。
- 在 LiveWatch 专用会话里选择支持图像输入的模型。DSH 拒绝附件时，LiveWatch 会显示投递失败及原因。
- LiveWatch 显示的投递结果对应 DSH 的消息接收回执。Agent 的回复在 DSH 会话里查看。
- 只对 DSH 有效。别的宿主（OpenClaw 等）需要各自的实现。

## 更新

先从托盘正常退出 DSH 桌面版，再更新桌面配置中的本地插件。

```powershell
Set-Location -LiteralPath 'D:\LiveWatch'
$pluginPath = (Resolve-Path -LiteralPath '.\dsh-plugin-livewatch-wake').Path.Replace('\', '/')
dsh plugin --profile desktop add "link:$pluginPath"
```

安装后重新打开 DSH 桌面版。打开 `LiveWatch.exe` 或运行 `Start-LiveWatch.cmd` 后，DSH 插件可从 HTTP MCP 领取任务。ACP 独立模式通过 `Start-WakeBridge.cmd` 启动。

## 卸载

```powershell
dsh plugin --profile desktop remove dsh-livewatch-wake
```

再把 `cordis.patch.yml` 里那段 `- insert:` 删掉，重启 DSH。
