# 桌面助手使用说明

双击便携目录里的 `LiveWatch.exe`，也可以用 `Start-LiveWatch.cmd`。在「采集」选择桌面或 OBS，调整画质和观察 FPS，然后点「保存并应用」。使用 OBS 时先启动 OBS 的虚拟摄像头。点击「开始采集」后，右侧最新故事板会显示采集画面。迁移、环境自检和开发环境重建见 [README](../README.md)。

## 本地判断和提示

在「视频小模型」勾选「启用视频小模型分流」，再点「保存并应用」。默认地址 `http://127.0.0.1:9931` 没有现有服务时，LiveWatch 会启动随附模型。随附服务在停止采集后继续运行，关闭分流或退出应用时停止。已有服务由其启动方管理。设置页的「运行状态」和「服务管理」显示当前连接、推理验证结果和服务来源。顶部「视频小模型」也显示最近一次推理结果与耗时。随附模型的输出在 `logs/local-model.log`。需要单独运行模型服务时，可以用 `Start-Local-Model.cmd`。 [llama.cpp 就绪检查说明](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#get-health-returns-health-check-result)

变化检测和定期概览触发本地判断。小模型优先看预设中的第一个有效关注区域（ROI），其余场景看当前画面，并参考当前程序的规则和最近三条同范围反馈。需要深入处理的事件会带上故事板供 agent 查看。低价值事件只记在观察历史，清晰的成功或错误可在窗口显示简短提示。进入 agent 待办的自动事件受去重和唤醒次数限制。用户点「问 agent…」提交的文字直接进入待办。**暂停观察**会停止自动判断和提示，录像继续。

## Agent 接入

打开窗口时会自动开启 MCP。在宿主注册「Agent」页显示的 Streamable HTTP 地址，默认是 `http://127.0.0.1:8791/mcp`。运行期间可以在该页关闭 MCP，重新打开窗口后会再次启用。DSH 可从项目的 `.agents/skills/` 发现该 Skill。也可以直接让 agent 读取项目内的 [LiveWatch Skill](../.agents/skills/dsh-live-watch/SKILL.md)。

DSH 的 HTTP MCP 客户端连接已运行的服务。先打开 LiveWatch，再调用 `watch_status` 验证连接，再用 `watch_frame` 查看最新故事板。面板的「测试事件」可用于确认 `watch_events` 能取得带图的事件。需要自动响应时，由宿主接入以下任务工具。

DSH 桌面版可使用项目的 [唤醒插件](../dsh-plugin-livewatch-wake/README.md)。插件把用户问题和故事板附件送入所配置工作区的 LiveWatch 会话。该会话需要支持图像输入的模型。使用 DSH 插件时，从日常运行的便携目录启动 LiveWatch。

### 语音唤醒与音源选择

在「Agent」页勾选「启用语音唤醒与中文离线转录」，再从「语音来源」选择录音设备、指定软件或所有系统播放声音。选择录音设备或指定软件时，点击「刷新列表」、选择目标并保存。录音设备留空时使用第一个可用设备。指定软件时，LiveWatch 采集所选进程及其子进程播放的音频。软件重启后，重新开始 LiveWatch 采集以连接新进程。「所有系统播放声音」采集 Windows 当前播放的声音。要听真实麦克风，请在「录音设备」选择它。两个播放取音选项需 Windows 11 或支持进程回环的 Windows 版本（内部版本 20348 起）。 [Microsoft 进程回环文档](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/)

OBS 虚拟摄像头提供画面。需要 OBS 选定的混音时，可在 OBS 把监听设备设为虚拟音频线路的播放端（例如 `CABLE Input`），给希望送到 LiveWatch 的音源开启监听，然后在 LiveWatch 选择线路的录音端（例如 `CABLE Output`）。OBS 已经在向普通播放设备监听输出时，也可在「软件播放的声音」选择 `obs64.exe`，采集 OBS 实际播放的声音。 [OBS 音频路由指南](https://obsproject.com/kb/video-call-streaming-tutorial)

存在多个同名软件实例时，列表会显示各自的进程号及可用的窗口标题。选中的实例重启后，先刷新列表并重新选择，再开始采集。

开始采集后，独立的声学唤醒模型监听音源。可以说「小助手，刚才弹出的提示是什么」，也可以先说「小助手」，再在五秒内开始说问题。选中的软件播放同样的话也会触发。声学模型命中后，才调用内置的中文 CPU 转录模型处理问题。关闭 MCP 仍可测试识别，开启 MCP 时问题和故事板会进入 Agent 待办。点击「停止采集」会关闭音源。 [sherpa-onnx 声学唤醒文档](https://k2-fsa.github.io/sherpa/onnx/kws/index.html)

在「Agent」勾选「转录模型常驻」并保存，LiveWatch 会在后台加载模型。停止采集时也保留，关闭常驻或退出应用后结束常驻模式。关闭常驻时，首次语音提问才加载，并在本次采集中复用。设置页显示模型是否已加载。

在「Agent → 唤醒词」可用 `/` 分隔多个词，例如 `小助手/小助理/Hey Siri`。文字会转换成带声调的拼音或英文音素；发音相同的写法可以只填一种。

自定义读法时，先填唤醒词的名称，再点击「录音登记」，选择一条唤醒词和录音设备，用相同的读法录两次，点击「确定」并保存设置。软件仅在本机配置中保存用于比对的音频特征。已登记的词按录音比对；清除该词的录音后，恢复按文字发音检测。录音样本使用相近的设备、语速和环境时效果更稳定。

| 工具 | 使用方式 |
|---|---|
| `watch_claim_task` | 带 `workerId` 和 `waitMs` 领取待办，得到任务 ID、租约、事件和可用故事板。长轮询可以在模型休眠时由宿主进程等待。 |
| `watch_review` | 传 `eventId`，或传带时区的 `utcTime`。可加 `offsetSec` 和 `count`（最多六帧）。返回真实取帧时间和 JPEG。最新录像尾部暂未写出时按 `not_ready` 重试。 |
| `watch_complete_task` | 带 `taskId`、`leaseToken`、`status`（`done` 或 `failed`）和 `summary`，结果出现在窗口和历史。相同结果可幂等重试。 |

项目提供本机命令桥接器。替换下例中的命令与参数为你的宿主入口。程序从标准输入接收 UTF-8 JSON，含 `task`、MCP 图片块 `images` 和 `mcp_url`，将 `{"summary":"分析结果"}` 写到标准输出。`task.task_id` 可用于宿主去重。租约到期后同一任务可能重新交付，宿主执行有外部副作用的操作时应使用相同 ID 幂等处理。

```powershell
.\runtime\python\python.exe -B -m scripts.agent_worker --port 8791 -- <你的宿主命令> <参数>
```

桥接器仅在领取任务后启动配置好的命令。DSH 等实际宿主需要各自的命令或接口适配，MCP 服务不会自行启动未配置的宿主。

## 回看和反馈

录像默认写入 `recordings`，采用每约两分钟一段的 H.264/MKV。程序以索引关联实时事件和归档帧。工作中如果要看清终端或编辑器的小字，可以提高面板上的「录像高度」并观察资源占用。「录像保留」可以启用自动清理，默认关闭。启用后只清理当前归档目录中有应用索引且已完成的到期录像，旧事件会标记录像已过期。

选中事件可以标记「有用」「误报」或「应当提醒」。规则可以按程序名、`obs` 画面源或全局作用域保存，支持停用、编辑和恢复历史版本。事件、任务、反馈和规则保存在 `data/assistant.sqlite3`。
