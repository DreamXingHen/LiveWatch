"""Cancellable one-shot microphone input for both enrollment dialogs."""
from subprocess import TimeoutExpired
from time import monotonic

from ..runtime import spawn
from ..sources.voice import microphone_command


def sample(worker, device, seconds):
    if worker.isInterruptionRequested():
        raise InterruptedError()
    command = [*microphone_command(device), '-t', str(seconds), '-f', 's16le', 'pipe:1']
    with spawn.popen(command) as process:
        deadline = monotonic() + seconds + 5
        try:
            while not worker.isInterruptionRequested() and monotonic() < deadline:
                try:
                    data, error = process.communicate(timeout=.1)
                except TimeoutExpired:
                    continue
                if process.returncode:
                    raise RuntimeError(error.decode('utf-8', 'replace')[:250] or '录音失败，请检查设备')
                return data
            raise InterruptedError('录音已停止或超时')
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


class CancellableDialog:
    def cancel_for_privacy(self):
        if self.worker:
            self.worker.requestInterruption()
            self.setEnabled(False)
        else:
            self.reject()
