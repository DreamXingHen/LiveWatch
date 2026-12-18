# LiveWatch 环境与模型

## 解压运行

在 [Releases](https://github.com/DreamXingHen/LiveWatch/releases) 的 Assets 下载 **LiveWatch-Windows-x64.zip**，完整解压到可写短路径，双击 **LiveWatch.exe** 直接打开面板。适用 Windows 10/11 x64 和 .NET Framework 4.8。启动器不联网下载，不检查 Release 标签或 ZIP 名称。

基础采集、录像、连接外部视觉服务可直接使用。本地视觉只需另放模型。 通过「设置 → 环境与模型」查看缺失项。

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

从 [Python 官网](https://www.python.org/downloads/windows/) 安装 Python 3.13 x64 完整版，勾选 pip 和 py 启动器。在 EXE 所在目录打开 PowerShell，手动创建[虚拟环境](https://docs.python.org/zh-cn/3.13/library/venv.html)，再用 pip 从 PyPI 安装依赖。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-speech.txt
~~~

完成后重启软件并在「环境与模型」重新检测。已有兼容的完整运行环境可以继续使用，无需重复安装。虚拟环境不随软件迁移，更换电脑或移动目录后请重新创建。文件检测只确认是否存在，实际可用性以加载结果为准。

开发源码另需 requirements.txt 中的依赖、FFmpeg、进程音频和视觉工具。Start-LiveWatch.cmd --check 会检查整套模型，缺少可选项时会报缺失。

如缺少 py 命令，可直接使用官网安装版 python.exe 的完整路径创建环境。请勿用面板内置的精简解释器创建虚拟环境。单独复制 EXE 无法启动。开发者可运行 setup/Build.ps1 构建启动器，无需发布标签或下载清单。
