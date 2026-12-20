# 中英声学唤醒模型

在「环境与模型」点击「自动创建 .venv」，按[环境说明](../setup/README.md)另行解压 `Zipformer-KWS-ZH-EN.zip` 和 `Zipformer-CTC-Small-ZH-INT8.zip`。前者检测唤醒词，后者转录唤醒后的中文问题。

LiveWatch 使用 sherpa-onnx 的 `sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20`，`epoch-13-avg-2`、`chunk-16-left-64` 的 ONNX 文件。Apache-2.0 模型来源和英文发音词典校验值见下方链接。 [官方模型说明](https://k2-fsa.github.io/sherpa/onnx/kws/pretrained_models/index.html) · [固定版本与校验值](https://huggingface.co/openEuler/sherpa-kws/blob/b73da3087e40072f6251351acd5f54a8c563bd11/README.md)

| 文件 | SHA-256 |
| --- | --- |
| `encoder.onnx` | `540ff509ed89bd22afe04bf7049a54bb1c95c6d8a18742ea9691910cdb5f859e` |
| `decoder.onnx` | `63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21` |
| `joiner.onnx` | `76f7a24ed0c08633af14b2ee377f747af880d3b65eeba2cd3f31f3380fb73e8d` |
| `tokens.txt` | `2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0` |
| `en.phone` | `f7000ec3a90544c0c7c16090d8951779c2b322e14dad5006290f498567d439ea` |
