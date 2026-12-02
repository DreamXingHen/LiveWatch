"""Encode frames supplied by the capture session. The recorder never opens a source."""

from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np

from ..paths import ffmpeg_path
from ..runtime import spawn

CODECS = (
    ("h264_nvenc", ("-preset", "p1", "-rc", "vbr", "-cq", "30", "-zerolatency", "1")),
    ("libx264", ("-preset", "veryfast", "-crf", "30", "-tune", "zerolatency")),
)
CAPTURE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
ARCHIVE_VERSION = 1
SEGMENT_SECONDS = 120
METADATA_INTERVAL = 0.5
QUEUE_BYTES = 64 * 1024 * 1024


@dataclass
class _Segment:
    path: Path
    process: subprocess.Popen
    continued_from: str | None
    frames: list[tuple[int, float]] = field(default_factory=list)
    updated_at: float = 0.0


class Recorder:
    """Queue shared RGB frames from one capture generation, and write segment indexes."""

    def __init__(self, out_dir: Path, height: int = 480, fps: int = 15, *,
                 capture_id: str, source: str, width: int, input_height: int):
        if not CAPTURE_ID.fullmatch(capture_id):
            raise ValueError("无效的采集批次 ID")
        if fps < 1 or min(width, input_height, height) < 2:
            raise ValueError("无效的录制尺寸或帧率")
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.height, self.fps = height, fps
        self.capture_id, self.source = capture_id, source
        self.width, self.input_height = width, input_height
        self.codec = ""
        self.gaps = 0
        self._error = ""
        self._stderr_tail: deque[str] = deque(maxlen=8)
        capacity = max(1, min(2 * fps, QUEUE_BYTES // (width * input_height * 3)))
        self._frames: queue.Queue[tuple[np.ndarray, int, float, bool]] = queue.Queue(capacity)
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._aborted = threading.Event()
        self._period_ns = round(1_000_000_000 / fps)
        self._next_sample: int | None = None
        self._last_timing: int | None = None
        self._last_captured_at = 0.0
        self._pending_gap = False
        self._segment: _Segment | None = None
        self._path: Path | None = None
        self._tag = uuid4().hex[:12]
        self._segment_number = 0
        self._worker = threading.Thread(target=self._write, name="recording", daemon=True)
        self._worker.start()

    def submit(self, frame: np.ndarray, frame_seq: int, captured_at: float, *,
               monotonic_ns: int | None = None) -> bool:
        """Accept an immutable RGB frame without waiting for the encoder.

        True also covers frames skipped by the configured sampling rate.
        False signals a full queue or a recorder that no longer accepts frames.
        """
        timing = monotonic_ns if monotonic_ns is not None else round(captured_at * 1_000_000_000)
        with self._lock:
            if self._closing.is_set() or not self.alive:
                return False
            if self._last_timing is not None:
                elapsed = timing - self._last_timing
                wall_elapsed = captured_at - self._last_captured_at
                discontinuity = elapsed < 0 or elapsed > 2.5 * self._period_ns
                clock_step = wall_elapsed < 0 or abs(wall_elapsed - elapsed / 1_000_000_000) > 1
                if discontinuity or clock_step:
                    self._pending_gap = True
                    self.gaps += 1
                    self._next_sample = None
            self._last_timing = timing
            self._last_captured_at = captured_at
            if self._next_sample is None:
                self._next_sample = timing
            # Capture arrival times can jitter on either side of the expected slot.
            if timing + self._period_ns // 4 < self._next_sample:
                return True
            periods = max(1, (timing - self._next_sample) // self._period_ns + 1)
            self._next_sample += periods * self._period_ns
            try:
                self._frames.put_nowait((frame, frame_seq, captured_at, self._pending_gap))
            except queue.Full:
                self._pending_gap = True
                self.gaps += 1
                return False
            self._pending_gap = False
            return True

    def _encoder_args(self, codec: str, options: tuple[str, ...]) -> list[str]:
        return ["-vf", f"scale=-2:{self.height}:flags=area,setsar=1", "-c:v", codec,
                *options, "-pix_fmt", "yuv420p", "-bf", "0", "-g", str(self.fps)]

    def _select_encoder(self) -> tuple[str, ...]:
        # A process waiting for stdin may be alive even though the encoder cannot start.
        for codec, options in CODECS:
            if self._aborted.is_set():
                break
            try:
                probe = spawn.run([
                    ffmpeg_path(), "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=size={self.width}x{self.input_height}:rate={self.fps}",
                    "-frames:v", "1", *self._encoder_args(codec, options), "-f", "null", "-",
                ], timeout=2.5)
                if probe.returncode == 0:
                    self.codec = codec
                    self._stderr_tail.clear()
                    return options
                self._stderr_tail.append(probe.stderr.decode(errors="replace").strip()[-400:])
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._stderr_tail.append(str(exc))
        raise RuntimeError(self._stderr_tail[-1] if self._stderr_tail else "没有可用的 H.264 编码器")

    def _open_segment(self, options: tuple[str, ...], previous: str | None) -> _Segment:
        self._segment_number += 1
        path = self.out_dir / f"lw-{self.capture_id}-{self._tag}-{self._segment_number:05}.mkv"
        args = [
            ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-n",
            "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{self.width}x{self.input_height}", "-framerate", str(self.fps),
            "-probesize", "32", "-analyzeduration", "1", "-i", "pipe:0",
            *self._encoder_args(self.codec, options), "-an",
            "-flush_packets", "1", "-cluster_time_limit", "250", "-f", "matroska", str(path),
        ]
        if self._aborted.is_set():
            raise RuntimeError("录制已中止")
        process = spawn.popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with self._lock:
            segment = _Segment(path, process, previous)
            self._segment, self._path = segment, path
        if self._aborted.is_set():
            process.kill()
        threading.Thread(target=self._drain_errors, args=(process,), daemon=True).start()
        return segment

    def _drain_errors(self, process: subprocess.Popen) -> None:
        assert process.stderr is not None
        with process.stderr:
            for line in process.stderr:
                if line.strip():
                    self._stderr_tail.append(line.decode(errors="replace").strip()[-400:])

    def _write_frame(self, segment: _Segment, frame: np.ndarray, seq: int, captured_at: float) -> None:
        if frame.dtype != np.uint8 or frame.shape != (self.input_height, self.width, 3):
            raise ValueError("录像帧尺寸或格式与采集源不一致")
        view = memoryview(np.ascontiguousarray(frame)).cast("B")
        stream = segment.process.stdin
        assert stream is not None
        # An unbuffered pipe is allowed to accept only part of a frame.
        while view:
            written = stream.write(view)
            if not written:
                raise BrokenPipeError("录像编码器未接收完整的帧")
            view = view[written:]
        segment.frames.append((seq, captured_at))

    def _write(self) -> None:
        options = None
        segment = None
        try:
            while not self._aborted.is_set():
                try:
                    frame, seq, captured_at, gap = self._frames.get(timeout=0.1)
                except queue.Empty:
                    if self._closing.is_set():
                        break
                    if segment is not None:
                        if segment.process.poll() is not None:
                            raise RuntimeError("录像编码器提前退出")
                        self._publish_active(segment)
                    continue
                if options is None:
                    options = self._select_encoder()
                if segment is None:
                    segment = self._open_segment(options, None)
                elif gap or len(segment.frames) >= self.fps * SEGMENT_SECONDS:
                    previous = segment.path.name if not gap else None
                    finished, segment = segment, None
                    self._finish_segment(finished)
                    segment = self._open_segment(options, previous)
                self._write_frame(segment, frame, seq, captured_at)
                self._publish_active(segment)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            detail = self._stderr_tail[-1] if self._stderr_tail else ""
            self._error = f"{exc} · {detail}" if detail else str(exc)
        finally:
            if segment is not None:
                try:
                    self._finish_segment(segment)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    self._error = self._error or str(exc)

    def _publish_active(self, segment: _Segment) -> None:
        if time.monotonic() - segment.updated_at >= METADATA_INTERVAL:
            self._write_metadata(segment, "recording")

    def _finish_segment(self, segment: _Segment) -> None:
        process = segment.process
        try:
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            try:
                code = process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                code = process.wait(timeout=2)
            self._write_metadata(segment, "complete" if code == 0 else "failed")
        finally:
            with self._lock:
                if self._segment is segment:
                    self._segment = None
        if code != 0:
            raise RuntimeError(self._stderr_tail[-1] if self._stderr_tail else "录像编码失败")

    def _write_metadata(self, segment: _Segment, state: str) -> None:
        # In an active file the tail may still be buffered by the muxer. Readers
        # check the decoded timestamp before serving any indexed candidate.
        frames = segment.frames
        meta = dict(
            version=ARCHIVE_VERSION, file=segment.path.name, capture_id=self.capture_id,
            source=self.source, codec=self.codec, container="matroska", height=self.height,
            fps=self.fps, state=state, frames=frames, continued_from=segment.continued_from,
            duration_sec=len(frames) / self.fps,
        )
        if frames:
            meta["started_at"] = datetime.fromtimestamp(frames[0][1], timezone.utc).isoformat()
            if state != "recording":
                meta["stopped_at"] = datetime.fromtimestamp(frames[-1][1], timezone.utc).isoformat()
        manifest = segment.path.with_suffix(".json")
        pending = segment.path.with_suffix(".json.tmp")
        pending.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
        segment.updated_at = time.monotonic()
        # On Windows a reader may briefly deny replacement of an open file.
        for attempt in range(3):
            try:
                pending.replace(manifest)
                break
            except PermissionError:
                if attempt == 2:
                    if state != "recording":
                        raise
                    break  # Publish the active index again on the next tick.
                time.sleep(0.02)

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def alive(self) -> bool:
        return self._worker.is_alive()

    @property
    def bytes_written(self) -> int:
        try:
            return self._path.stat().st_size if self._path else 0
        except OSError:
            return 0

    def diagnostics(self) -> str:
        return self._error or (self._stderr_tail[-1] if self._stderr_tail and not self.alive else "")

    def stop(self) -> Path | None:
        """Drain queued frames, close encoder stdin, and leave a playable MKV."""
        with self._lock:
            self._closing.set()
        self._worker.join(timeout=6)
        if self._worker.is_alive():
            with self._lock:
                self._aborted.set()
                process = self._segment.process if self._segment else None
            if process is not None and process.poll() is None:
                process.kill()
            self._worker.join(timeout=2)
            self._error = self._error or "录像结束超时，末尾可能不完整"
        return self._path
