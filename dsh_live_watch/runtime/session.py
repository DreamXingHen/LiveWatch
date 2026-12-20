"""Coordinate the lifetime of capture, observation, and recording."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from queue import Empty, Full, Queue
import threading
import time
import uuid
from math import floor

from ..config import Settings
from ..core.events import EventState, FrameRef, Observation
from ..core.pipeline import Pipeline
from ..sources.archive import prune_completed, review_recording
from ..sources.capture import CaptureSource, probe_ddagrab
from ..sources.presets import load_presets
from ..sources.process import foreground_process_name
from ..sources.recorder import Recorder
from ..sources.vlm import Vlm
from ..sources.voice import VoiceInput
from .assistant import Assistant
from .state import AppState
from .storage import Storage


@dataclass
class _CaptureRun:
    source: CaptureSource
    name: str
    pipeline: Pipeline
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stopped: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    frames: Queue = field(default_factory=lambda: Queue(maxsize=1))
    recorder: Recorder | None = None
    reader: threading.Thread | None = None
    observer: threading.Thread | None = None
    voice_frames: tuple = ()
    latest_sample: tuple[FrameRef, str | None] | None = None


class Session:
    def __init__(self, settings: Settings, state: AppState, presets: list[dict] | None = None,
                 *, storage: Storage | None = None):
        self.settings = settings
        self.state = state
        self.storage = storage
        self._preset_override = presets
        self.events = EventState()
        self._assistant = Assistant(self.events, storage, on_error=state.log)
        self.pipeline: Pipeline | None = None
        self.vlm: Vlm | None = None
        self._assistant.policy.mode = settings.reaction_mode
        self.voice = VoiceInput(state)
        self._enrolling_voice = False
        self.private = settings.privacy
        self._resume_capture = self._resume_paused = False
        self.manual_voice = self.manual_recording = None
        self._vlm_connection: object | None = None
        self._run: _CaptureRun | None = None
        self._lifecycle = threading.RLock()
        self._observations = threading.Lock()
        self._maintenance = threading.Lock()
        self._next_cleanup = 0.0
        self._closed = False
        self.voice.set_asr_resident(settings.voice_asr_resident)

    @property
    def source(self):
        run = self._run
        return run.source if run else None

    @property
    def recorder(self):
        run = self._run
        return run.recorder if run else None

    def set_private(self, enabled):
        with self._lifecycle:
            if self._closed or enabled == self.private:
                return
            self.private = enabled
            self.settings.privacy = enabled
            if enabled:
                self._resume_capture = bool(self._run and not self._run.finished.is_set())
                self._resume_paused = self.paused
                self._stop_locked()
                self.state.log("隐私暂停 · 已停止画面、录像与语音监听")
            elif self._resume_capture:
                self._start_locked(paused=self._resume_paused)
            else:
                self._apply_voice()

    @property
    def recording_enabled(self):
        return self.settings.cold_backup if self.manual_recording is None else self.manual_recording

    def toggle_recording(self):
        with self._lifecycle:
            run = self._run
            if self.private or not run or run.finished.is_set() or run.name == 'file':
                return
            if self.state.snapshot()['recorder']['status'] == 'error':
                self._stop_recorder(run)
                self.manual_recording = True
            else:
                self.manual_recording = not self.recording_enabled
            if self.manual_recording:
                self._start_recorder(run)
            else:
                self._stop_recorder(run)
                self.state.set_recorder(status="off", detail="录像已停止")

    @property
    def listening(self):
        if self.manual_voice is not None:
            return self.manual_voice
        return self.settings.voice_enabled and (self.settings.voice_independent or
                bool(self._run and not self._run.finished.is_set()))

    def toggle_voice(self):
        with self._lifecycle:
            if not self.private and not self._closed:
                if self._enrolling_voice:
                    return
                self.manual_voice = not self.listening or self.state.snapshot()["voice"]["status"] == "error"
                self._apply_voice()

    def start(self) -> None:
        with self._lifecycle:
            if not self.private and not self._closed and (self._run is None or self._run.finished.is_set()):
                self._stop_locked()
                self._start_locked()

    def _start_locked(self, *, engine: str | None = None, paused: bool = False, retry: bool = False) -> None:
        if self.private:
            return
        s = self.settings
        presets = self._preset_override
        if presets is None:
            presets = load_presets(s.presets_dir)
        foreground = foreground_process_name if s.source == "desktop" else None
        w, h = self._capture_size()
        self.pipeline = Pipeline(s, presets=presets, foreground=foreground, capture_size=(w, h))
        self.pipeline.set_paused(paused)
        self.state.set_pipeline(**self.pipeline.stats_snapshot())

        fps = self._capture_fps()
        self.state.set_capture(status="starting", detail="正在打开画面源", width=w, height=h,
                               fps=0, frames=0, engine="", last_frame_ts=0.0)
        try:
            if s.source == "file" and not s.file_path:
                raise ValueError("来源是 file 但没填文件路径")
            if engine is None:
                if s.source == "desktop":
                    engine = "ddagrab" if probe_ddagrab().get("ok") else "gdigrab"
                else:
                    engine = s.source
            extra = dict(srt_port=s.srt_port, srt_secret=s.srt_secret) if s.source == "srt" else {}
            source = CaptureSource(w, h, fps, source=s.source, engine=engine, file_path=s.file_path, **extra)
        except Exception as exc:
            self.state.set_capture(status="error", detail=f"采集失败：{exc}", engine=engine or "",
                                   width=w, height=h, fps=0, frames=0, last_frame_ts=0.0)
            self.state.set_recorder(status="off", detail="画面源不可用", path=None, bytes=0)
            self.state.log(f"采集源失败：{exc}", "error")
            self._apply_voice()
            return

        run = _CaptureRun(source, s.source, self.pipeline)
        self._run = run
        self.state.set_capture(status="starting", detail=f"启动中（{source.engine}）",
                               width=w, height=h, fps=0, engine=source.engine,
                               frames=0, last_frame_ts=0.0)
        self.state.log(f"采集源启动：{s.source} / {source.engine} / {w}×{h}@{fps}")
        if self.recording_enabled and (s.source == 'srt' or (s.source == 'obs' and retry)):
            self.state.set_recorder(status="starting", detail="等待第一帧", path=None, bytes=0, gaps=0)
        else:
            self._start_recorder(run)
        if not source.source_is_file:
            run.observer = threading.Thread(target=self._observe_live, args=(run,),
                                            name="observation", daemon=True)
            run.observer.start()
        run.reader = threading.Thread(target=self._read, args=(run,), name="capture", daemon=True)
        run.reader.start()
        self._apply_voice()

    def _capture_fps(self) -> int:
        s = self.settings
        return max(s.fps, s.cold_backup_fps) if s.source != "file" and s.cold_backup else s.fps

    def _capture_size(self) -> tuple[int, int]:
        s = self.settings
        width, height = s.capture_size
        if s.source != "file" and s.cold_backup and s.cold_backup_height > height:
            target = s.cold_backup_height
            return round(width * target / height / 2) * 2, target
        return width, height

    def stop(self) -> None:
        with self._lifecycle:
            self._stop_locked()
            if self.listening:
                self._apply_voice()

    def close(self) -> None:
        with self._lifecycle:
            self._closed = True
            self._stop_locked()
            self.voice.set_asr_resident(False)
            self._assistant.stop()

    def _stop_locked(self) -> None:
        run, self._run = self._run, None
        if run:
            run.stopped.set()
        self.voice.stop()
        with self._observations:
            self._assistant.discard_pending()
        if run:
            run.source.stop()
            for thread in (run.reader, run.observer):
                if thread and thread is not threading.current_thread():
                    thread.join(timeout=2)
            self._stop_recorder(run)
        self.state.set_capture(status="idle", detail="等待开始采集", width=0, height=0, fps=0,
                               frames=0, engine="", last_frame_ts=0.0)

    def restart(self, new_settings: Settings | None = None) -> None:
        with self._lifecycle:
            if self._closed:
                return
            if new_settings is not None:
                self.settings = new_settings
                self._assistant.policy.mode = new_settings.reaction_mode
                self.voice.set_asr_resident(new_settings.voice_asr_resident)
                self._apply_vlm_locked()
            paused = self.paused
            self._stop_locked()
            self._start_locked(paused=paused)

    def apply_settings(self, settings: Settings) -> None:
        with self._lifecycle:
            if self._closed:
                return
            previous = self.settings
            if previous.cold_backup != settings.cold_backup:
                self.manual_recording = None
            if (previous.voice_enabled, previous.voice_independent) != (settings.voice_enabled, settings.voice_independent):
                self.manual_voice = None
            old_input = self._capture_size(), self._capture_fps()
            self.settings = settings
            self._assistant.policy.mode = settings.reaction_mode
            self.voice.set_asr_resident(settings.voice_asr_resident)

            if (previous.vlm_enabled, previous.vlm_url, previous.vlm_model) != (
                settings.vlm_enabled, settings.vlm_url, settings.vlm_model
            ):
                self._apply_vlm_locked()

            capture_changed = (
                (previous.source, previous.resolution, previous.cells, previous.sheet_width) !=
                (settings.source, settings.resolution, settings.cells, settings.sheet_width)
                or old_input != (self._capture_size(), self._capture_fps())
                or settings.source == "srt" and (previous.srt_port, previous.srt_secret) != (settings.srt_port, settings.srt_secret)
                or settings.source == "file" and previous.file_path != settings.file_path
            )
            if self._run is None or self._run.finished.is_set():
                if capture_changed:
                    self._stop_locked()
                self._apply_voice()
                return
            if capture_changed:
                self.restart()
                return

            if any(getattr(previous, name) != getattr(settings, name) for name in vars(settings)
                   if name.startswith('voice_') and name != 'voice_asr_resident'):
                self._apply_voice()

            with self._observations:
                if self.pipeline:
                    self.pipeline.s = settings
            if (previous.cold_backup, previous.cold_backup_dir, previous.cold_backup_height,
                previous.cold_backup_fps) != (settings.cold_backup, settings.cold_backup_dir,
                                              settings.cold_backup_height, settings.cold_backup_fps):
                self.restart_recorder()
            self._schedule_cleanup()

    def _start_recorder(self, run: _CaptureRun) -> None:
        s = self.settings
        if not self.recording_enabled or run.name == "file":
            detail = "文件回放期间不录制" if self.recording_enabled else "录像已关闭"
            self.state.set_recorder(status="off", detail=detail, path=None, bytes=0, gaps=0)
            return
        try:
            w, h = run.pipeline.capture_size
            run.recorder = Recorder(s.backup_dir.resolve(), s.cold_backup_height, s.cold_backup_fps,
                                    capture_id=run.id, source=run.name, width=w, input_height=h)
            self.state.set_recorder(status="starting", detail="等待录像帧", path=None, bytes=0, gaps=0)
            self._schedule_cleanup()
        except Exception as exc:
            self.state.set_recorder(status="error", detail=f"冷备失败：{exc}", path=None, bytes=0)
            self.state.log(f"冷备启动失败：{exc}", "error")

    def _stop_recorder(self, run: _CaptureRun) -> None:
        recorder, run.recorder = run.recorder, None
        if recorder:
            try:
                path = recorder.stop()
                self.state.set_recorder(status="off", detail="录像已停止",
                                        path=str(path) if path else None, bytes=recorder.bytes_written)
            except Exception as exc:
                self.state.set_recorder(status="error", detail=f"录像收尾失败：{exc}")

    def _report_recorder(self, run: _CaptureRun) -> None:
        recorder = run.recorder
        if recorder is None or run.stopped.is_set():
            return
        path = recorder.path
        if not recorder.alive:
            status, detail = "error", recorder.diagnostics() or "录制器已中断"
        elif recorder.bytes_written:
            status, detail = "recording", f"录制中（{recorder.codec}）"
        else:
            status, detail = "starting", "等待录像帧"
        if run.recorder is recorder and not run.stopped.is_set():
            self.state.set_recorder(status=status, detail=detail, path=str(path) if path else None,
                                    bytes=recorder.bytes_written, gaps=recorder.gaps)

    def apply_cold_backup(self) -> None:
        with self._lifecycle:
            run = self._run
            if run is None:
                return
            if run.name != "file" and (run.source.fps != self._capture_fps()
                                      or run.pipeline.capture_size != self._capture_size()):
                self.restart()
            elif self.settings.cold_backup and run.recorder is None:
                self._start_recorder(run)
            elif not self.settings.cold_backup:
                self._stop_recorder(run)
            self._schedule_cleanup()

    def _schedule_cleanup(self) -> None:
        minutes = self.settings.archive_retention_minutes
        if minutes <= 0 or time.monotonic() < self._next_cleanup or not self._maintenance.acquire(False):
            return
        self._next_cleanup = time.monotonic() + 60
        directory = self.settings.backup_dir

        def cleanup():
            try:
                removed = prune_completed(directory, before=time.time() - minutes * 60)
                if removed:
                    self.state.log(f"按保留期限清理了 {removed} 段已完成录像")
            finally:
                self._maintenance.release()

        threading.Thread(target=cleanup, name="archive-maintenance", daemon=True).start()

    def restart_recorder(self) -> None:
        with self._lifecycle:
            if self._run:
                self._stop_recorder(self._run)
                self._start_recorder(self._run)

    def apply_vlm(self) -> None:
        with self._lifecycle:
            if not self._closed:
                self._apply_vlm_locked()

    def _apply_vlm_locked(self) -> None:
        s = self.settings
        self.vlm = None
        self._vlm_connection = None
        status = "off"
        detail = "未启用"
        if s.vlm_enabled:
            try:
                self.vlm = Vlm(s.vlm_url, s.vlm_model)
                status, detail = "connecting", "正在连接模型服务"
            except ValueError as exc:
                status, detail = "unreachable", str(exc)
        self._assistant.set_model(None)
        self.state.set_vlm(status=status, detail=detail, url=s.vlm_url, healthy=False,
                           inference_status="idle", inference_detail="", last_ms=None)

    def refresh_vlm_health(self) -> None:
        client = self.vlm
        if client is None:
            return
        ready = client.health()
        with self._lifecycle:
            if self._closed or client is not self.vlm:
                return
            status = "ready" if ready else "unreachable"
            current = self.state.snapshot()["vlm"]
            if ready and current["service_error"]:
                self.state.set_vlm(service_source="external", service_error="")
            if current["status"] == status:
                return
            connection = object() if ready else None
            self._vlm_connection = connection
            self._assistant.set_model(None)
            self.state.set_vlm(status=status, healthy=ready,
                               detail="已连接" if ready else "等候模型服务 · 如持续失败请查看模型日志",
                               inference_status="checking" if ready else "idle", inference_detail="", last_ms=None)
            size = self._capture_size()
        if connection is not None:
            self._measure_inference(connection, client.check_inference, size)
            with self._lifecycle:
                if not self._closed and connection is self._vlm_connection:
                    self._assistant.set_model(partial(self._assess, client, connection))

    def _assess(self, client: Vlm, connection: object, observation, rules, feedback):
        return self._measure_inference(connection, client.assess, observation, rules, feedback, raise_errors=True)

    def _measure_inference(self, connection: object, infer, *args, **kwargs):
        started = time.monotonic()
        result = None
        error = ""
        try:
            result = infer(*args, **kwargs)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        if result is not None or error:
            elapsed = round((time.monotonic() - started) * 1000)
            with self._lifecycle:
                current = self.state.snapshot()["vlm"]
                if not self._closed and connection is self._vlm_connection:
                    self.state.set_vlm(inference_status="error" if error else "ok",
                                       inference_detail=error, last_ms=elapsed)
                    if error and error != current["inference_detail"]:
                        self.state.log(f"小模型推理失败：{error}", "warn")
        return result

    def set_paused(self, value: bool) -> None:
        with self._observations:
            if self.pipeline:
                self.pipeline.set_paused(value)
                if value:
                    self._assistant.discard_pending()
                self.state.set_pipeline(paused=value)
                self.state.log("已暂停观察，录像状态保持" if value else "已继续观察")

    @property
    def paused(self) -> bool:
        return bool(self.pipeline and self.pipeline.paused)

    def recent_events(self, count=40) -> list[dict]:
        return self.events.recent(count)

    def event_images(self, seq: int) -> list[tuple[str, bytes]]:
        return self.events.images(seq)

    def latest_storyboard(self) -> bytes:
        run = self._run
        return run.pipeline.latest_frame() if run else b""

    def emit_test_event(self) -> dict | None:
        if self.pipeline is None:
            return None
        jpeg = self.latest_storyboard()
        rec = self.events.push(dict(kind="test", label="测试事件（手动触发）", urgency="fast",
                                    salience=5, score=0.0, t_rel=0.0, cells=0,
                                    images=[("storyboard", jpeg)] if jpeg else []))
        self.state.log(f"已生成测试事件 #{rec['seq']}")
        return rec

    def ask(self, text: str) -> str:
        question = text.strip()
        if not question or len(question) > 1000:
            raise ValueError("问题须为 1–1000 字")
        run = self._run
        if not run or run.latest_sample is None:
            raise ValueError("尚无画面，请在采集开始后提问")
        ref, archive_dir = run.latest_sample
        image = run.pipeline.latest_frame()
        obs = Observation(ref, dict(kind="question", label="用户提问", question=question,
                                    archive_dir=archive_dir),
                          [("storyboard", image)] if image else [], request_id=uuid.uuid4().hex)
        return self._assistant.ask(obs)

    def start_independent_voice(self):
        with self._lifecycle:
            if self.settings.voice_independent and not self._run:
                self._apply_voice()

    def _apply_voice(self) -> None:
        settings = self.settings
        run = self._run
        if run and run.finished.is_set():
            run = None
        if not self.private and not self._closed and self.listening and not self._enrolling_voice:
            application = settings.voice_application if settings.voice_source == 'application' else None
            self.voice.start(settings.voice_device, settings.voice_wake_word,
                             partial(self._on_voice_question, run), application=application,
                             system=settings.voice_source == 'system', recordings=settings.voice_wake_recordings,
                             track=settings.voice_source if settings.voice_source.startswith('tts_') else None,
                             vad=settings.voice_vad, verify=settings.voice_verify, profile=settings.voice_profile,
                             similarity=settings.voice_similarity, threshold=settings.voice_threshold,
                             test=settings.voice_test, snapshot=lambda: self._voice_frames(run))
        else:
            self.voice.stop()

    @staticmethod
    def _voice_frames(run):
        if not run or run.pipeline.paused or run.finished.is_set():
            return ()
        frames = run.voice_frames
        if not frames or time.monotonic_ns() - frames[-1][0].captured_monotonic_ns > 3_000_000_000:
            return ()
        return frames

    def set_voice_enrollment(self, active: bool) -> None:
        with self._lifecycle:
            if not self._closed:
                self._enrolling_voice = active
                self._apply_voice()

    def _on_voice_question(self, run: _CaptureRun, voice_run, question: str) -> None:
        with self._lifecycle:
            if ((run is not None and (self._run is not run or run.finished.is_set())) or not self.settings.mcp_enabled
                    or not self.voice.is_current(voice_run)):
                return
            try:
                context = getattr(voice_run, 'context', None)
                if context or run is None:
                    self._ask_voice(question, context)
                else:
                    self.ask(question)
            except Exception as error:
                self.state.set_voice('delivery_error', f'已转录，投递失败：{error}')
                self.state.log(f'语音问题投递失败：{error}', 'warn')

    def _ask_voice(self, question, context):
        from io import BytesIO
        from PIL import Image
        wake, end = context or ((), ())
        pictures = []
        frames = list(wake)
        if end and (not frames or end[-1][0] != frames[-1][0]):
            frames.append(end[-1])
        if frames:
            ref, directory, _ = (wake or end)[-1]
            tiles = []
            for _, _, rgb in frames:
                tile = Image.fromarray(rgb)
                tile.thumbnail((1536 // len(frames), 720))
                tiles.append(tile)
            sheet = Image.new('RGB', (sum(tile.width for tile in tiles), max(tile.height for tile in tiles)))
            x = 0
            for tile in tiles:
                sheet.paste(tile, (x, 0))
                x += tile.width
            output = BytesIO()
            sheet.save(output, 'JPEG', quality=85)
            pictures.append(('storyboard', output.getvalue()))
        else:
            ref = FrameRef(uuid.uuid4().hex, 'voice', 0, time.time(), time.monotonic_ns())
            directory = None
        meta = dict(kind='question', label='语音提问', question=question, archive_dir=directory,
                    voice_source=self.settings.voice_source, speaker_verified=self.settings.voice_verify,
                    frame_offsets_ms=[round((frame.captured_at - ref.captured_at) * 1000) for frame, _, _ in frames])
        return self._assistant.ask(Observation(ref, meta, pictures, request_id=uuid.uuid4().hex))

    def review(self, *, event_id=None, utc_time=None, offset_sec=0.0, count=1):
        if event_id is not None:
            event = self.storage.event(event_id) if self.storage else None
            if event is None:
                return {"status": "not_found"}, []
            if not event.get("archive_dir"):
                return {"status": "no_recording"}, []
            return review_recording(Path(event["archive_dir"]), capture_id=event["capture_id"],
                                    frame_seq=event["frame_seq"], offset_sec=offset_sec, count=count)
        return review_recording(self.settings.backup_dir, utc_time=utc_time,
                                offset_sec=offset_sec, count=count)

    def _read(self, run: _CaptureRun) -> None:
        frame_times = deque()
        last_report = float("-inf")
        next_observation = None
        last_seq = -1
        error = ""
        try:
            for frame, seq, elapsed in run.source.frames():
                if run.stopped.is_set():
                    break
                now, steady = time.time(), time.monotonic_ns()
                if last_seq < 0 and run.name in ('obs', 'srt') and self.recording_enabled:
                    with self._lifecycle:
                        if run.stopped.is_set() or self._run is not run:
                            return
                        if run.recorder is None:
                            self._start_recorder(run)
                last_seq = seq
                recorder = run.recorder
                directory = None
                if recorder and recorder.submit(frame, seq, now, monotonic_ns=steady):
                    directory = str(getattr(recorder, "out_dir", self.settings.backup_dir))
                ref = FrameRef(run.id, run.name, seq, now, steady)
                run.latest_sample = (ref, directory)
                if self.listening and not run.pipeline.paused:
                    previous = run.voice_frames
                    if previous and now - previous[0][0].captured_at >= 1.5:
                        previous = previous[-1:]
                    run.voice_frames = previous[:1] + ((ref, directory, frame),)
                else:
                    run.voice_frames = ()
                if run.source.source_is_file:
                    self._observe(run, (frame, ref, elapsed, directory))
                elif next_observation is None or elapsed >= next_observation:
                    interval = 1 / self.settings.fps
                    if next_observation is None:
                        next_observation = elapsed + interval
                    else:
                        missed = floor((elapsed - next_observation) / interval)
                        next_observation += (missed + 1) * interval
                    payload = (frame, ref, elapsed, directory)
                    try:
                        run.frames.put_nowait(payload)
                    except Full:
                        try:
                            run.frames.get_nowait()
                        except Empty:
                            pass
                        run.frames.put_nowait(payload)

                frame_times.append(steady)
                while frame_times and steady - frame_times[0] > 2_000_000_000:
                    frame_times.popleft()
                if elapsed - last_report >= 0.5 and not run.stopped.is_set():
                    last_report = elapsed
                    self.state.set_capture(status="running", detail=f"{run.name} / {run.source.engine}",
                                           frames=seq + 1, last_frame_ts=now,
                                           fps=round(len(frame_times) / 2, 1))
                    self._report_recorder(run)
                    self._schedule_cleanup()
        except Exception as exc:
            error = str(exc)
        finally:
            run.finished.set()
        if run.stopped.is_set():
            return
        if run.source.source_is_file and not error:
            self.state.set_capture(status="finished", detail="回放结束", frames=last_seq + 1)
            threading.Thread(target=self._finish_capture, args=(run,), daemon=True).start()
            return
        detail = error or run.source.stderr_tail() or "采集已中断"
        if run.name == "obs":
            detail = f"正在等待 OBS 虚拟摄像头。\n{detail}"
        if run.name in ('srt', 'obs'):
            self.state.set_capture(status="starting", detail="画面源中断，2 秒后重连")
            self.state.log(f"{run.name} 即将重连 · {detail}", "warn")
        elif run.source.engine == "ddagrab":
            self.state.log("桌面复制中断，切换到 gdigrab", "warn")
        else:
            self.state.set_capture(status="error", detail=detail)
            self.state.log(detail, "error")
        threading.Thread(target=self._finish_capture, args=(run,), daemon=True).start()

    def _finish_capture(self, run: _CaptureRun) -> None:
        if run.name in ('obs', 'srt') and run.stopped.wait(2):
            return
        with self._lifecycle:
            if self._run is not run or run.stopped.is_set():
                return
            self.voice.stop()
            if run.name in ('obs', 'srt'):
                paused = self.paused
                self._stop_locked()
                self._start_locked(paused=paused, retry=True)
            elif run.source.engine == "ddagrab":
                paused = self.paused
                self._stop_locked()
                self._start_locked(engine="gdigrab", paused=paused)
            else:
                self._stop_recorder(run)
                self._apply_voice()
                if self.recording_enabled and not run.source.source_is_file:
                    self.state.set_recorder(status="off", detail="采集已中断，录像已停止")

    def _observe_live(self, run: _CaptureRun) -> None:
        while not run.stopped.is_set():
            try:
                payload = run.frames.get(timeout=0.2)
            except Empty:
                if run.finished.is_set():
                    return
                continue
            try:
                self._observe(run, payload)
            except Exception as exc:
                self.state.log(f"分析画面失败：{exc}", "error")

    def _observe(self, run: _CaptureRun, payload) -> None:
        frame, ref, elapsed, directory = payload
        with self._observations:
            if run.stopped.is_set() or run.pipeline.paused:
                return
            observation = run.pipeline.ingest(frame, ref.frame_seq, elapsed)
            if observation:
                images = observation.pop("images")
                observation["archive_dir"] = directory
                self._assistant.submit(Observation(ref, observation, images))
            self.state.set_pipeline(**run.pipeline.stats_snapshot(),
                                    routing_dropped=self._assistant.dropped)
