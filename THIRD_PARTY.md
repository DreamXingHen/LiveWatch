# 第三方组件与模型

本仓库自有代码按 [Apache-2.0](LICENSE) 发布。第三方源码、二进制文件、模型权重和样本各自遵循上游条款。此清单用于定位组件，不能代替随构建提供的许可与声明。

- Windows 便携运行环境使用 [CPython](https://docs.python.org/3/license.html)，保留运行目录内的 LICENSE.txt。数值计算使用 [NumPy](https://numpy.org/doc/stable/license.html)。
- 音视频工具包括 [FFmpeg](https://ffmpeg.org/legal.html)，推理工具使用 [llama.cpp / GGML](https://github.com/ggml-org/llama.cpp)。分发前应按实际构建选项检查适用许可、版权声明和对应源码的提供方式。
- 界面使用 [PySide6 / Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html) 和 Shiboken，图像处理使用 [Pillow](https://pillow.readthedocs.io/en/stable/about.html#license)。请保留上游许可、动态库与对应的替换方式。
- 语音环境见 [requirements-speech.txt](requirements-speech.txt)，使用 sherpa-onnx、pypinyin。Zipformer 唤醒与转录模型、Silero VAD、CAM++、LFM3-VL 权重另行分发。逐项核对对应模型卡和来源，特别注意量化文件的来源与使用条件。
