"""Launch the bundled local vision model and own only the process we start."""

import argparse
import socket
import subprocess

from ..paths import LLAMA_SERVER, MODELS_DIR, ROOT
from . import spawn

MODEL_PORT = 9931
MODEL_URL = f"http://127.0.0.1:{MODEL_PORT}"
MODEL_LOG = ROOT / "logs" / "local-model.log"


def model_command(port: int = MODEL_PORT, context: int = 4096) -> list[str]:
    directory = MODELS_DIR / "LFM3-VL-2B-GGUF"
    weights = directory / "LFM3-VL-2B-Q4_K_M.gguf"
    projector = directory / "mmproj-LFM3-VL-2B-Q8_0.gguf"
    for path in (LLAMA_SERVER, weights, projector):
        if not path.is_file():
            raise FileNotFoundError(f"缺少模型组件：{path}")
    return [str(LLAMA_SERVER), "-m", str(weights), "-mm", str(projector), "-ngl", "99",
            "-c", str(context), "--host", "127.0.0.1", "--port", str(port), "--no-ui"]


def stop_process(process) -> None:
    if process and process.poll() is None:
        process.terminate()
        process.wait(timeout=3)


class LocalModel:
    def __init__(self, state):
        self.state = state
        self.process = None

    def apply(self, enabled: bool, url: str) -> None:
        if not enabled or url.rstrip("/") != MODEL_URL:
            self.stop()
            self.state.set_vlm(service_source="external" if enabled else "off", service_error="")
            return
        if self.process and self.process.poll() is None:
            self.state.set_vlm(service_source="bundled", service_error="")
            return
        try:
            with socket.create_connection(("127.0.0.1", MODEL_PORT), timeout=0.25):
                self.state.set_vlm(service_source="external", service_error="")
                return  # There is already a service or another owner on this port.
        except OSError:
            pass
        try:
            args = model_command()
            MODEL_LOG.parent.mkdir(parents=True, exist_ok=True)
            with MODEL_LOG.open("wb") as log:
                self.process = spawn.popen(args, stdout=log, stderr=subprocess.STDOUT)
            self.state.set_vlm(service_source="bundled", service_error="")
            self.state.log("正在启动随附小模型，详细输出见 logs/local-model.log")
        except OSError as exc:
            self.state.set_vlm(service_source="bundled", service_error=str(exc))
            self.state.log(f"随附小模型启动失败：{exc}", "error")

    def stop(self) -> None:
        stop_process(self.process)
        self.process = None


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the bundled LiveWatch vision model")
    parser.add_argument("--port", type=int, default=MODEL_PORT)
    parser.add_argument("--context", type=int, default=4096)
    options = parser.parse_args()
    if not 1 <= options.port <= 65535 or options.context <= 0:
        parser.error("Invalid port or context size")
    process = spawn.popen(model_command(options.port, options.context), stdout=None, stderr=None)
    try:
        return process.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        stop_process(process)


if __name__ == "__main__":
    raise SystemExit(main())
