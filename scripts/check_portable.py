"""Check the files and imports required by the Windows portable launcher."""

import struct
import sys
from pathlib import Path

from dsh_live_watch.paths import FFMPEG, LLAMA_SERVER, MODELS_DIR, PROCESS_AUDIO, ROOT
from dsh_live_watch.sources.transcription import MODEL_FILE, TOKENS_FILE
from dsh_live_watch.sources.wake_words import MODEL_DIR as KWS_DIR, MODEL_FILES as KWS_FILES, keyword_tokens


def main() -> int:
    runtime = ROOT / "runtime" / "python"
    if Path(sys.executable).resolve().parent != runtime or struct.calcsize("P") != 8:
        print("Expected the bundled Windows x64 Python.", file=sys.stderr)
        return 1

    model_dir = MODELS_DIR / "LFM3-VL-2B-GGUF"
    required = (
        ROOT / "run.pyw",
        FFMPEG,
        PROCESS_AUDIO,
        LLAMA_SERVER,
        model_dir / "LFM3-VL-2B-Q4_K_M.gguf",
        model_dir / "mmproj-LFM3-VL-2B-Q8_0.gguf",
        MODEL_FILE,
        TOKENS_FILE,
        *(KWS_DIR / name for name in KWS_FILES),
    )
    missing = [path.relative_to(ROOT) for path in required if not path.is_file() or path.stat().st_size == 0]
    if missing:
        for path in missing:
            print(f"Missing: {path}", file=sys.stderr)
        return 1

    import numpy
    import sherpa_onnx
    from PIL import Image
    from dsh_live_watch.app import main as app_main

    print(f"Python {sys.version.split()[0]} x64: {sys.executable}")
    print(f"NumPy {numpy.__version__}, Pillow {Image.__version__}, Qt and {app_main.__module__}: OK")
    if not callable(getattr(sherpa_onnx.OfflineRecognizer, "from_zipformer_ctc", None)):
        print("sherpa-onnx does not support the bundled Chinese model.", file=sys.stderr)
        return 1
    if not callable(getattr(sherpa_onnx, "KeywordSpotter", None)):
        print("sherpa-onnx does not support keyword spotting.", file=sys.stderr)
        return 1
    keyword_tokens("小助手")
    print("FFmpeg, Windows process audio, llama-server, KWS, transcription and vision models: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
