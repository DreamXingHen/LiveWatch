# LiveWatch 组件部署

从项目根目录执行。构建需要 Windows x64 及 .NET Framework 4.8。启动器不依赖 Python，组件清单直接编入 EXE。

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup\Build.ps1
.\LiveWatch.exe --setup
~~~

自动化检测可用 PowerShell 的 Start-Process 等待图形子系统程序。以下示例假设离线 ZIP 已在项目下的 packages 目录。

~~~powershell
$exe = ".\LiveWatch.exe"
(Start-Process $exe -ArgumentList '--install-from packages --basic' -Wait -PassThru).ExitCode
(Start-Process $exe -ArgumentList '--verify --basic' -Wait -PassThru).ExitCode
(Start-Process $exe -ArgumentList '--install-from packages' -Wait -PassThru).ExitCode
(Start-Process $exe -ArgumentList '--verify' -Wait -PassThru).ExitCode
~~~

--check 按存在性和大小检查，--verify 再核对所有文件哈希。默认检查全部组件，--basic 只查基础。返回 0 表示成功，2 表示不完整，1 表示操作异常。--install-from 仅使用本地包，缺失时不会联网，完成后不会开启主程序。

## 发布约定

[组件版本 v2026.12.18-lite.1](https://github.com/DreamXingHen/LiveWatch/releases/tag/v2026.12.18-lite.1) 使用下列固定文件名。发布前在干净目录测试，确认所有运行库与模型允许再分发。组件放在 GitHub Release 的 Assets，不提交进 Git。仅变更主程序时可沿用原组件链接，不要重新压缩同名附件。

| 用途 | 文件 | 下载 | 展开 |
| --- | --- | ---: | ---: |
| 基础环境，面板与采集 | `LiveWatch-runtime-r1.zip` | 168.3 MiB | 417.3 MiB |
| 语音唤醒、转录和声纹 | `LiveWatch-speech-r1.zip` | 86.5 MiB | 104.6 MiB |
| 视觉模型与推理服务 | `LiveWatch-vision-r1.zip` | 1283.5 MiB | 1347.5 MiB |

组件 ZIP 根目录与程序根目录对齐，使用正斜杠相对路径，不包含目录条目、个人配置、音色和日志。components.tsv 按 ZIP 内顺序记录，标题行为 @组件名、文件名、字节数、SHA-256，后续每行是文件字节数、SHA-256、相对路径。若更新依赖，使用新版本号，同步修改 Installer.cs 中 Tag、重新生成清单并编译，验证所有哈希后再发布。详情见 [GitHub Release 文档](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)。

## 离线回归测试

在项目根目录使用 Python 3.11+ 执行 `python setup/test_offline.py D:\packages`，替换为实际附件目录。脚本在系统临时目录验证缺包提示、部署窗口、坏包拒绝、基础安装、补装、同大小损坏和修复。预期会输出一次坏包错误。请预留 4 GiB 磁盘空间。
