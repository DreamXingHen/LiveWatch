"""Locate and decode frames from this application's recording manifests."""

from __future__ import annotations

import json
import math
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..paths import ffmpeg_path
from ..runtime import spawn
from .recorder import ARCHIVE_VERSION, CAPTURE_ID

LEGACY_STEM = re.compile(r"\d{8}-\d{6}")
FIRST_FRAME_TIME = re.compile(rb"Parsed_showinfo_\d+[^\r\n]*?\bn:\s*0\s+pts:[^\r\n]*?pts_time:(\S+)")
MAX_MANIFEST_SIZE = 2 * 1024 * 1024


@dataclass(frozen=True)
class _Segment:
    path: Path
    capture_id: str
    state: str
    source: str | None
    fps: float
    frames: tuple[tuple[int, float], ...]
    continued_from: str | None


def _number(value) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("需要有限数值")
    return float(value)


def _utc(value) -> float:
    if isinstance(value, str):
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("时间需要带时区")
        return moment.timestamp()
    return _number(value)


def _managed_path(root: Path, manifest: Path, filename: str) -> Path:
    if filename not in (manifest.with_suffix(".mkv").name, manifest.with_suffix(".mp4").name):
        raise ValueError("录像文件与索引不匹配")
    path = root / filename
    if path.resolve().parent != root:
        raise ValueError("录像文件不在归档目录")
    return path


def _read_manifest(root: Path, manifest: Path) -> dict:
    if manifest.resolve().parent != root or manifest.stat().st_size > MAX_MANIFEST_SIZE:
        raise ValueError("录像索引超出归档范围")
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("无效的录像索引")
    return meta


def _load_segments(root: Path, capture_id: str | None) -> list[_Segment]:
    pattern = f"lw-{capture_id}-*.json" if capture_id else "lw-*.json"
    segments = []
    for manifest in root.glob(pattern):
        try:
            meta = _read_manifest(root, manifest)
            if meta.get("version") != ARCHIVE_VERSION:
                continue
            identifier = meta["capture_id"]
            if not CAPTURE_ID.fullmatch(identifier) or (capture_id and identifier != capture_id):
                continue
            fps = _number(meta["fps"])
            if fps <= 0:
                continue
            frames = tuple((int(seq), _number(timestamp)) for seq, timestamp in meta["frames"])
            if any(previous[0] >= current[0] for previous, current in zip(frames, frames[1:])):
                continue
            path = _managed_path(root, manifest, meta["file"])
            segments.append(_Segment(path, identifier, meta["state"], meta.get("source"), fps,
                                     frames, meta.get("continued_from")))
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            continue
    return segments


def prune_completed(out_dir: Path, before: float) -> int:
    """Expire completed recordings written by this app; retain small index tombstones."""
    root = Path(out_dir).resolve()
    count = 0
    for manifest in root.glob("lw-*.json"):
        try:
            meta = _read_manifest(root, manifest)
            if meta.get("version") != ARCHIVE_VERSION or meta.get("state") != "complete":
                continue
            capture_id = meta["capture_id"]
            if not CAPTURE_ID.fullmatch(capture_id) or not manifest.name.startswith(f"lw-{capture_id}-"):
                continue
            if _utc(meta["stopped_at"]) >= before:
                continue
            frames = meta["frames"]
            if not frames:
                continue
            path = _managed_path(root, manifest, meta["file"])
            if path.suffix != ".mkv":
                continue
            path.unlink(missing_ok=True)
            meta.update(state="expired", frames=frames if len(frames) < 2 else [frames[0], frames[-1]])
            pending = manifest.with_suffix(".retention.tmp")
            pending.write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
            pending.replace(manifest)
            count += 1
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
    return count


def _find_frame(segments: list[_Segment], target: float, field: int) -> tuple[_Segment, int] | None:
    by_name = {segment.path.name: segment for segment in segments}
    candidates = []
    for segment in segments:
        first, last = sorted((segment.frames[0][field], segment.frames[-1][field]))
        if first <= target <= last:
            candidates.append(segment)
            continue
        previous = by_name.get(segment.continued_from)
        if previous and previous.capture_id == segment.capture_id and previous.frames[-1][field] < target < first:
            candidates.extend((previous, segment))
    if not candidates:
        return None
    return min(
        ((segment, index) for segment in candidates for index in range(len(segment.frames))),
        key=lambda entry: abs(entry[0].frames[entry[1]][field] - target),
    )


def _jpeg(path: Path, seek: float, timeout: float, *, expected_pts: float | None = None) -> bytes:
    input_format = "matroska" if path.suffix == ".mkv" else "mov"
    verify = expected_pts is not None
    filters = "scale='min(1920,iw)':-2" + (",showinfo" if verify else "")
    p = spawn.run([
        ffmpeg_path(), "-hide_banner", "-loglevel", "info" if verify else "error", "-nostdin",
        *(["-copyts"] if verify else []),
        "-protocol_whitelist", "file,pipe", "-ss", f"{seek:.6f}", "-f", input_format, "-i", str(path),
        "-map", "0:v:0", "-frames:v", "1", "-an", "-vf", filters, "-fps_mode", "passthrough",
        "-c:v", "mjpeg", "-q:v", "3", "-threads", "1", "-f", "image2pipe", "pipe:1",
    ], timeout=timeout)
    if verify:
        match = FIRST_FRAME_TIME.search(p.stderr)
        try:
            timestamp = float(match.group(1)) if match else math.inf
        except ValueError:
            return b""
        if not math.isfinite(timestamp) or abs(timestamp - expected_pts) > 0.002:
            return b""
    return p.stdout if p.returncode == 0 and p.stdout.startswith(b"\xff\xd8") and p.stdout.endswith(b"\xff\xd9") else b""


def _review_frames(segment: _Segment, index: int, segments: list[_Segment], count: int) -> tuple[dict, list[bytes]]:
    report = {"status": "ok", "capture_id": segment.capture_id, "source": segment.source,
              "frames": [], "precision": "indexed"}
    images = []
    started = time.monotonic()
    failure = "gap"
    followers = {item.continued_from: item for item in segments
                 if item.capture_id == segment.capture_id and item.continued_from}
    for _ in range(count):
        if index >= len(segment.frames):
            following = followers.get(segment.path.name)
            if following is None:
                break
            segment, index = following, 0
        if not segment.path.is_file():
            failure = "not_ready" if segment.state == "recording" else "expired"
            break
        # Matroska timestamps are rounded to milliseconds. Seek between the
        # previous and target presentation times to select the indexed frame.
        seek = max(0.0, (index - 0.35) / segment.fps)
        remaining = 8.0 - (time.monotonic() - started)
        if remaining <= 0:
            failure = "timeout"
            break
        try:
            jpeg = _jpeg(segment.path, seek, min(remaining, 3.0), expected_pts=index / segment.fps)
        except (OSError, subprocess.TimeoutExpired):
            jpeg = b""
        if not jpeg:
            failure = "not_ready" if segment.state == "recording" else "decode_error"
            break
        seq, timestamp = segment.frames[index]
        report["frames"].append({"segment": segment.path.name, "frame_seq": seq,
                                 "captured_at": timestamp, "segment_offset_sec": index / segment.fps})
        images.append(jpeg)
        index += 1
    else:
        return report, images
    if not images:
        report["status"] = failure
    else:
        report["partial"] = True
    return report, images


def _legacy_review(root: Path, timestamp: float, count: int) -> tuple[dict, list[bytes]] | None:
    for manifest in root.glob("*.json"):
        if not LEGACY_STEM.fullmatch(manifest.stem):
            continue
        try:
            meta = _read_manifest(root, manifest)
            if meta.get("codec") not in ("h264_nvenc", "libx264"):
                continue
            start = datetime.fromisoformat(meta["started_at"]).timestamp()
            duration = _number(meta["duration_sec"])
            if not start <= timestamp < start + duration:
                continue
            path = _managed_path(root, manifest, meta["file"])
            if not path.is_file():
                return {"status": "expired"}, []
            jpeg = _jpeg(path, timestamp - start, 3.0)
            if not jpeg:
                return {"status": "decode_error"}, []
            return {"status": "ok", "precision": "approximate", "partial": count != 1,
                    "frames": [{"segment": path.name, "estimated_at": timestamp,
                                "segment_offset_sec": timestamp - start}]}, [jpeg]
        except (OSError, KeyError, TypeError, ValueError, OverflowError, subprocess.TimeoutExpired):
            continue
    return None


def review_recording(out_dir: Path, *, capture_id: str | None = None, frame_seq: int | None = None,
                     utc_time: float | str | None = None, offset_sec: float = 0.0,
                     count: int = 1) -> tuple[dict, list[bytes]]:
    """Return resolution status, actual indexed frame timestamps, and JPEGs.

    An event is identified by capture ID and frame sequence. A direct lookup
    uses Unix epoch seconds or a timezone-aware ISO timestamp.
    """
    event_lookup = capture_id is not None or frame_seq is not None
    try:
        offset = _number(offset_sec)
        if not -600 <= offset <= 600 or type(count) is not int or not 1 <= count <= 6:
            raise ValueError("偏移须在 ±600 秒内，帧数须为 1–6")
        if event_lookup:
            if (not isinstance(capture_id, str) or not CAPTURE_ID.fullmatch(capture_id)
                    or type(frame_seq) is not int or frame_seq < 0 or utc_time is not None):
                raise ValueError("须提供有效的采集批次及帧序号")
            target, field = frame_seq, 0
        else:
            target, field = _utc(utc_time) + offset, 1
    except (TypeError, ValueError, OverflowError) as exc:
        return {"status": "invalid_request", "detail": str(exc)}, []

    root = Path(out_dir).resolve()
    indexed = _load_segments(root, capture_id)
    segments = [segment for segment in indexed if segment.frames]
    match = _find_frame(segments, target, field)
    if event_lookup and offset and match:
        anchor, index = match
        target, field = anchor.frames[index][1] + offset, 1
        match = _find_frame(segments, target, field)
    if match:
        return _review_frames(*match, segments, count)
    if not event_lookup:
        legacy = _legacy_review(root, target, count)
        if legacy is not None:
            return legacy
    if any(segment.state == "recording" and (not segment.frames or target > segment.frames[-1][field])
           for segment in indexed):
        return {"status": "not_ready"}, []
    return {"status": "gap" if indexed else "not_found"}, []
