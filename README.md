# <img src="assets/mark.png" width="32" alt=""> LiveWatch

## 面板导航

薄荷青眼睛图标代表 LiveWatch。左侧选画面来源并点「保存并应用」，再点右上角「开始采集」。右侧故事板中的播放图形是等待提示。下方可切换「观察记录」与「运行日志」。

顶部六张状态卡分别显示采集、观察、录像、视频小模型、语音唤醒和 Agent 接口的状态。将鼠标停在卡片上可查看详情。颜色含义和排查方法见[状态卡](docs/SETTINGS.md#状态卡)。

## 后台与设置

收至托盘后，原有任务继续运行。左击托盘图标或再次启动同一目录的程序即可返回。右击托盘可退出，关闭主窗口也会退出面板。「通用与关于」可查看版本、恢复偏好，或启用登录 Windows 时启动、启动后收至托盘。这两项默认关闭。移动软件前请先关闭登录启动，在新位置重新启用。托盘不可用时会最小化到任务栏。

「暂停观察」保留采集和录像。「隐私暂停」会停止画面、录像、语音监听与登记录音，也可在托盘菜单切换。解除时恢复本次暂停前的采集状态。隐私暂停会跨重启保留，重新启动软件后画面仍需手动开启。已保存的历史、已交给 Agent 的任务、MCP 服务和常驻模型不受影响。

画面、录像和语音监听均有单独的快捷按钮。录像需要正在采集的画面。常用操作可以在「通用与关于」绑定全局快捷键。详见[配置与排查](docs/SETTINGS.md)。

## 解压运行

在 [Releases](https://github.com/DreamXingHen/LiveWatch/releases) 的 Assets 下载 **LiveWatch-Windows-x64.zip**，完整解压到可写短路径，双击 **LiveWatch.exe** 直接打开面板。适用 Windows 10/11 x64 和 .NET Framework 4.8。启动器不联网下载，不检查 Release 标签或 ZIP 名称。

基础采集、录像、连接外部视觉服务可直接使用。本地视觉只需另放模型。通过「设置 → 环境与模型」查看缺失项。

主包包含面板运行文件和原生工具，无需预装 Python。GitHub 的 Source code / Code → Download ZIP 仅提供开发源码，未包含便携运行文件。

### 按需添加模型

把相应 ZIP 的内容直接解压到软件目录下的 models 文件夹，可从面板打开该目录。请避免多套一层同名文件夹。压缩包可改名，解压后的目录和文件名须保留。

| 功能 | 模型包 | 解压后的路径 |
| --- | --- | --- |
| 本地视觉 | LFM3-VL-2B-GGUF.zip | models/LFM3-VL-2B-GGUF/ |
| 语音唤醒 | Zipformer-KWS-ZH-EN.zip | models/Zipformer-KWS-ZH-EN/ |
| 中文转录 | Zipformer-CTC-Small-ZH-INT8.zip | models/Zipformer-CTC-Small-ZH-INT8/ |
| 人声检测 | silero_vad.zip | models/silero_vad.onnx |
| 声纹筛选 | campplus.zip | models/campplus.onnx |

唤醒后转录需要同时准备唤醒和转录模型。按需添加人声检测及声纹模型。

### 语音唤醒和转录的 Python 环境

在「环境与模型」点击「自动创建 .venv」并确认。也可以从「语音 → 准备语音环境」进入。程序启动和采集不会触发安装。桌面或 OBS 采集、录像和视觉分析都不需要语音环境。已有完整语音依赖时可跳过创建。

1. 优先复用本机 Python 3.13 x64。没有可用版本时，程序从 [Python 官网](https://www.python.org/downloads/windows/) 下载 3.13.17 x64 安装包，核对 SHA-256 后按当前用户安装到 `runtime/python313`，不更改 PATH。
2. 在 LiveWatch 目录创建独立的 `.venv`，从 PyPI 安装 `requirements-speech.txt` 指定的 sherpa-onnx 2.0.0、pypinyin 0.55.0 及依赖 sherpa-onnx-core 2.0.0。首次准备通常需要联网，建议至少预留 300 MiB，模型另计。进度和日志在面板中显示。
3. 将所需模型包解压到 `models` 后点击「重新检测」。语音唤醒与转录至少需要上表中的两个 Zipformer 模型。开启声纹筛选还需放入人声检测和声纹模型。回到「语音」勾选启用，选择音源，点击「保存并应用」。首次成功创建后通常无需重启。

两款软件各用自己目录里的 `.venv`，不要复制或共用。仅用 Personal-TTS 把麦克风传给 LiveWatch 时，Personal-TTS 无需创建环境，也无需下载 X-ASR 或合成模型。

**停止和修复**  准备过程中可以停止。Windows 正在安装 Python 时需等该步骤结束。缺少依赖时可选「修复 .venv」，已齐全时可选「校验并修复 .venv」。重建会将旧环境保留在 `.setup/venv-backup-*`。遇到环境被占用时，关闭语音并保存，重启面板后再试。查看 `logs/environment.log` 和 `.setup/python-install.log`（仅运行 Python 安装器时生成）。手动创建仍可作为备用，见[环境说明](setup/README.md)。

LiveWatch 是 Windows 桌面助手。它从桌面或 OBS 收集画面，生成故事板和本地录像。可选视觉模型可以保持安静、在窗口提示，或把值得进一步处理的事件交给 Agent。也可以启用本机中文转录和语音唤醒。

[双电脑陪伴助手设置](docs/TWO_PC.md) · [使用说明](docs/ASSISTANT_USAGE.md) · [LiveWatch Skill](.agents/skills/dsh-live-watch/SKILL.md) · [DSH 唤醒插件](dsh-plugin-livewatch-wake/README.md)

## 启动

1. 在 Windows x64 上打开便携包目录，例如 `D:\LiveWatch`，双击 `LiveWatch.exe`（也可使用 `Start-LiveWatch.cmd`）。启动后按需手动开始采集。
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

在 Windows 开发者命令提示符或 PowerShell 中，用 .NET Framework C# 编译器构建便携启动器。`LiveWatch.exe` 和运行资源应位于同一目录。根目录的启动器随源码提交。请保留整个 `assets/` 目录，图标源文件与构建说明见[应用图标](setup/README.md#应用图标)。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup\Build.ps1
```

## 从源码运行

GitHub 版提交源码、文档、预设和测试。便携运行库、模型、`config.json`、数据库、日志和录像由 `.gitignore` 排除。

已经有完整便携包时，把主程序中的 `runtime/python/`、`pydeps/` 和 `vendor/` 按原目录结构复制到源码目录，即可使用 `Start-LiveWatch.cmd`。模型单独解压到 `models/`，离线语音环境按上文准备。保存设置后会生成本机的 `config.json`。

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
| 按软件采集音频 | `vendor/process-audio.exe`，主包包含。[源码和构建命令](scripts/process_audio.cpp) | [Microsoft 进程回环文档](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/) |
| 本机视觉推理 | Windows x64 llama.cpp 构建解压到 `vendor/llama.cpp/`，保留 `llama-server.exe` 和随附 DLL | [llama.cpp 构建](https://github.com/ggml-org/llama.cpp/releases) |
| 随附视觉模型 | `models/LFM3-VL-2B-GGUF/LFM3-VL-2B-Q4_K_M.gguf` 及同目录 `mmproj-LFM3-VL-2B-Q8_0.gguf` | [Liquid AI 模型](https://huggingface.co/LiquidAI/LFM3-VL-2B-GGUF/tree/main) |
| 中文离线转录 | `models/Zipformer-CTC-Small-ZH-INT8/model.int8.onnx` 及同目录 `tokens.txt` | [中文模型文件](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/tree/220fccc) |
| 人声断句 | `models/silero_vad.onnx` | [Silero v5](https://modelscope.cn/models/pengzhendong/silero-vad/resolve/master/silero_vad.onnx) · SHA256 `2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f` |
| 声纹比对 | `models/campplus.onnx` | [3D-Speaker CAM++ 中文 16 kHz](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx) · SHA256 `e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25` |
| 离线声学唤醒 | `models/Zipformer-KWS-ZH-EN/` 内的三个 ONNX 文件、`tokens.txt` 和 `en.phone` | [模型文件与校验值](docs/WAKE_MODEL.md) |

完整测试需要可用的语音依赖、唤醒模型、FFmpeg 和可写的 `tmp/` 目录。运行测试可用 `.venv` 的 Python，或便携目录的 `runtime/python/python.exe`。测试使用本机回环接口。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
node --test .\dsh-plugin-livewatch-wake\test\delivery.test.js
```

## 本机数据与发布

源码、说明、Skill、游戏预设、测试、启动脚本及 EXE 同步到本机 GitHub 工作目录。主程序 ZIP 另带面板运行文件。

| 保留在运行环境的内容 | 同步说明 |
|---|---|
| `runtime/`、`pydeps/`、`vendor/`、`wheels/`、`.venv/` | Python、依赖和第三方可执行文件属于便携环境。已有副本可继续使用。 |
| `models/` | 包含本地模型权重。下载来源见上文。 |
| `config.json`、`data/`、`recordings/` | 包含本机设置、历史、截图与录像。个人迁移可另行拷贝。 |
| `logs/`、`tmp/`、缓存 | 本机生成，可能含调试数据或绝对路径。 |

默认录像在 `recordings/`，事件和规则在 `data/assistant.sqlite3`，日志在 `logs/`。个人迁移时退出应用后再复制这些目录。旧记录可能带原录像的绝对路径，通过 `watch_review` 按时间查询可以用到新目录中的录像。

用 Git 或 GitHub Desktop 提交时可用 `git status --short --ignored` 核对提交范围。发布源码时提交 Git 管理的文件。完整工作目录可能同时含有本地模型和运行数据。 [GitHub 忽略规则说明](https://docs.github.com/en/get-started/git-basics/ignoring-files)

## 本地维护

自有代码采用 [Apache-2.0](LICENSE)。另见[第三方组件与模型](THIRD_PARTY.md)和[更新日志](CHANGELOG.md)。

维护者在完整工作目录双击 `Publish.cmd`，可更新同盘 `Github Programming` 下同名仓库的公开文件和 `Release` 下已有的主包，并校验三份内容。可用环境变量 `LOCAL_GITHUB_ROOT` 更换目标根目录。仅校验运行 `Publish.cmd --check`。脚本不联网、不提交、不推送，不删除仓库旧文件。遇到仓库独立修改时先手动合并。

该脚本用于更新已有主包。运行文件从原主包提取，需匹配脚本内的校验值。新增公开文件请更新 `scripts/public-files.txt`。只有清单内的源码、启动器、文档等进入主包。不要把模型、个人配置、录音、日志或本地环境加入清单。升级运行文件需另行审核来源、许可和运行文件摘要。
