# LiveWatch

推荐从 [GitHub Releases](https://github.com/DreamXingHen/LiveWatch/releases/latest) 的 Assets 下载 **LiveWatch-Windows-x64-Lite.zip**。含新版启动器的 Code → Download ZIP 和 Source code 也能使用同样的部署流程。

## 首次安装与补装

1. Windows 10/11 x64（.NET Framework 4.8）。将整个 ZIP 解压到自己可写的短路径，例如 `D:\LiveWatch`。双击 `LiveWatch.exe`，无需预装 Python。请保留同目录源码。
2. 启动器在本机检查组件。首次默认全选，按需取消可选项，再点「一键安装并启动」。仅采集或使用外部视觉服务时可只装基础环境。需要语音唤醒时勾选语音，使用本地视觉分流时勾选视觉。安装后到相应设置页启用功能。
3. 以后直接启动，已跳过的组件不会反复提示。通过「设置 → 组件 → 管理组件」或双击 `管理组件.cmd` 补装。补装后重启应用，修复占用中的文件前先退出主程序及相关服务。

| 功能 | 对应附件 | 下载 | 展开 |
| --- | --- | ---: | ---: |
| 基础环境，面板与采集 | `LiveWatch-runtime-r1.zip` | 168.3 MiB | 417.3 MiB |
| 语音唤醒、转录和声纹 | `LiveWatch-speech-r1.zip` | 86.5 MiB | 104.6 MiB |
| 视觉模型与推理服务 | `LiveWatch-vision-r1.zip` | 1283.5 MiB | 1347.5 MiB |

- **离线安装**。从 [固定版本 v2026.12.18-lite.1](https://github.com/DreamXingHen/LiveWatch/releases/tag/v2026.12.18-lite.1) 下载所选的组件 ZIP，保留原文件名，无需解压。放在 EXE 旁或 `packages/` 目录，或点击「选离线包目录」。手动指定目录时只读取本地文件。两台电脑可复用同一份组件包。
- **网络失败**。确认该版本已发布、附件可访问，检查磁盘空间。下载中断后再次安装可续传。下载缓存位于 `.setup/`，成功后自动清除相应下载文件。校验失败的离线 ZIP 请移走或重新下载。
- **校验与修复**。日常启动检查文件是否存在和大小。安装前按 EXE 内嵌清单校验 ZIP 的 SHA-256，再验证写入文件。点「完整校验」可发现同大小损坏，再点安装修复。修复会替换清单内不匹配的文件，自定义模型请另外命名或先备份。不会清除个人设置、日志和录音。
- **维护**。开发与发布流程、离线命令见 [组件说明](setup/README.md)。

LiveWatch 是 Windows 桌面助手。它从桌面或 OBS 收集画面，生成故事板和本地录像。可选视觉模型可以保持安静、在窗口提示，或把值得进一步处理的事件交给 Agent。也可以启用本机中文转录和语音唤醒。

[双电脑陪伴助手设置](docs/TWO_PC.md) · [使用说明](docs/ASSISTANT_USAGE.md) · [LiveWatch Skill](.agents/skills/dsh-live-watch/SKILL.md) · [DSH 唤醒插件](dsh-plugin-livewatch-wake/README.md)

## 启动

1. 在 Windows x64 上打开便携包目录，例如 `D:\LiveWatch`，双击 `LiveWatch.exe`（也可使用 `Start-LiveWatch.cmd`）。首次按上文部署组件。启动后按需手动开始采集。
2. 在「采集」选择桌面、OBS 虚拟摄像头、远端 OBS（SRT）或原始视频文件。使用远端 OBS 时先在 LiveWatch 开始采集，再从游戏机推流。使用本地虚拟摄像头时先启动摄像头。
3. 在「视频小模型」启用视觉分流并查看服务状态，默认接入 `http://127.0.0.1:9931`。选择「本地陪伴」可关闭画面自动投递，保留本地短提示。
4. 在「语音」页启用唤醒与离线转录、选择音源和转录模型常驻策略。与 Personal-TTS 分轨联动时，选「远端麦克风」。默认唤醒词为「小助手」，可用 `/` 分隔多个词，也可录音登记读法。独立的声学模型先检测唤醒词，命中后才转录。 [语音设置](docs/ASSISTANT_USAGE.md#语音唤醒与音源选择)

5. 需要自动回应时，在「Agent」页检查 MCP 地址并连接宿主。打开「仅测试语音」可先检查识别结果，实用时取消勾选。编辑后都需点击「保存并应用」。

[配置项、默认值与排查](docs/SETTINGS.md) · [声纹登记与分轨](docs/TWO_PC.md#再接声音)

在任一已配齐资产的目录中可以运行 `Start-LiveWatch.cmd --check`，核对便携 Python、依赖、模型和数据目录写入权限。

## MCP 与 DSH

默认 MCP 地址为 `http://127.0.0.1:8791/mcp`，实际地址以「Agent」页为准。使用 DSH 的 HTTP 注册时，先打开 LiveWatch，再由 DSH 连接。搬动程序目录时，只要端口相同，已有 HTTP MCP 注册仍可用。DSH 唤醒插件的安装来源和 `workspacePath` 应使用新目录。配置和安装见 [DSH 插件说明](dsh-plugin-livewatch-wake/README.md)。保留 `.agents/skills/`，让 Agent 从对应工作区加载 Skill。

同时保留运行版和开发副本时，通常只启动其中一份。两份同时运行需各自配置 MCP 端口和视觉模型地址，并在宿主注册要连接的实例。

## 构建 EXE

在 Windows 开发者命令提示符或 PowerShell 中，用 .NET Framework C# 编译器构建便携启动器。`LiveWatch.exe` 和运行资源应位于同一目录。根目录的启动器随源码提交。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup\Build.ps1
```

## 从源码运行

GitHub 版提交源码、文档、预设和测试。便携运行库、模型、`config.json`、数据库、日志和录像由 `.gitignore` 排除。

已经有完整便携包时，把其中的 `runtime/python/`、`pydeps/`、`vendor/` 和 `models/` 按原目录结构复制到源码目录，即可使用 `Start-LiveWatch.cmd`。保存设置后会生成本机的 `config.json`。

也可以使用 Windows x64 Python 3.13 建立开发环境。采集需要可执行的 FFmpeg，可放在 `vendor/ffmpeg/ffmpeg.exe` 或加入系统 `PATH`。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B run.pyw
```

按需准备本机模型资产，并保留上游许可证。

| 功能 | 所需文件 | 来源 |
|---|---|---|
| FFmpeg 采集与录像 | `vendor/ffmpeg/ffmpeg.exe`，或在 `PATH` 中提供 `ffmpeg` | [FFmpeg Windows 构建](https://ffmpeg.org/download.html#build-windows) |
| 按软件采集音频 | `vendor/process-audio.exe`，基础组件包含。[源码和构建命令](scripts/process_audio.cpp) | [Microsoft 进程回环文档](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/) |
| 本机视觉推理 | Windows x64 llama.cpp 构建解压到 `vendor/llama.cpp/`，保留 `llama-server.exe` 和随附 DLL | [llama.cpp 构建](https://github.com/ggml-org/llama.cpp/releases) |
| 随附视觉模型 | `models/LFM3-VL-2B-GGUF/LFM3-VL-2B-Q4_K_M.gguf` 及同目录 `mmproj-LFM3-VL-2B-Q8_0.gguf` | [Liquid AI 模型](https://huggingface.co/LiquidAI/LFM3-VL-2B-GGUF/tree/main) |
| 中文离线转录 | `models/Zipformer-CTC-Small-ZH-INT8/model.int8.onnx` 及同目录 `tokens.txt` | [中文模型文件](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/tree/220fccc) |
| 人声断句 | `models/silero_vad.onnx` | [Silero v5](https://modelscope.cn/models/pengzhendong/silero-vad/resolve/master/silero_vad.onnx) · SHA256 `2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f` |
| 声纹比对 | `models/campplus.onnx` | [3D-Speaker CAM++ 中文 16 kHz](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx) · SHA256 `e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25` |
| 离线声学唤醒 | `models/Zipformer-KWS-ZH-EN/` 内的三个 ONNX 文件、`tokens.txt` 和 `en.phone` | [模型文件与校验值](docs/WAKE_MODEL.md) |

运行测试可用 `.venv` 的 Python，或便携目录的 `runtime/python/python.exe`。测试使用本机回环接口。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
node --test .\dsh-plugin-livewatch-wake\test\delivery.test.js
```

## 本机数据与发布

源码、说明、Skill、游戏预设、测试、启动脚本及 EXE 同步到本机 GitHub 工作目录。启动器和内嵌清单需一起更新。

| 保留在运行环境的内容 | 同步说明 |
|---|---|
| `runtime/`、`pydeps/`、`vendor/`、`wheels/`、`.venv/` | Python、依赖和第三方可执行文件属于便携环境。已有副本可继续使用。 |
| `models/` | 包含本地模型权重。下载来源见上文。 |
| `config.json`、`data/`、`recordings/` | 包含本机设置、历史、截图与录像。个人迁移可另行拷贝。 |
| `logs/`、`tmp/`、缓存 | 本机生成，可能含调试数据或绝对路径。 |

默认录像在 `recordings/`，事件和规则在 `data/assistant.sqlite3`，日志在 `logs/`。个人迁移时退出应用后再复制这些目录。旧记录可能带原录像的绝对路径，通过 `watch_review` 按时间查询可以用到新目录中的录像。

用 Git 或 GitHub Desktop 提交时可用 `git status --short --ignored` 核对提交范围。发布源码时提交 Git 管理的文件。完整工作目录可能同时含有本地模型和运行数据。 [GitHub 忽略规则说明](https://docs.github.com/en/get-started/git-basics/ignoring-files)
