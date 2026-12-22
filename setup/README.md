# LiveWatch 环境与模型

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

**停止和修复**  准备过程中可以停止。Windows 正在安装 Python 时需等该步骤结束。缺少依赖时可选「修复 .venv」，已齐全时可选「校验并修复 .venv」。重建会将旧环境保留在 `.setup/venv-backup-*`。遇到环境被占用时，关闭语音并保存，重启面板后再试。查看 `logs/environment.log` 和 `.setup/python-install.log`（仅运行 Python 安装器时生成）。

### 备用方式

如需手动创建，请使用带 pip 和 py 启动器的 Python 3.13 x64 完整版，在 LiveWatch.exe 所在目录打开 PowerShell。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-speech.txt
~~~

手动安装完成后重启软件并在「环境与模型」重新检测。已有兼容的完整运行环境可以继续使用，无需重复安装。虚拟环境不随软件迁移，更换电脑或移动目录后请重新创建。文件检测只确认是否存在，实际可用性以加载结果为准。

开发源码另需 requirements.txt 中的依赖、FFmpeg、进程音频和视觉工具。Start-LiveWatch.cmd --check 会检查整套模型，缺少可选项时会报缺失。

如缺少 py 命令，可直接使用官网安装版 python.exe 的完整路径创建环境。请勿用面板内置的精简解释器创建虚拟环境。单独复制 EXE 无法启动。开发者可运行 setup/Build.ps1 构建启动器，无需发布标签或下载清单。

## 应用图标

`assets/app.svg` 是图标原稿，`assets/mark.png` 用于展示。构建启动器时请保留 `assets/app.ico`，执行 `setup/Build.ps1` 会将多尺寸图标嵌入 EXE。
