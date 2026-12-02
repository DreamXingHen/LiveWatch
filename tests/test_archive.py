"""Archive replay against an actual FFmpeg encoder, without a screen or OBS device."""
from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from dsh_live_watch.paths import ROOT
from dsh_live_watch.sources.archive import prune_completed, review_recording
from dsh_live_watch.sources.recorder import Recorder


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tmp")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def play(self, samples):
        recorder = Recorder(self.directory, 64, 4, capture_id="obs-fixture", source="obs",
                            width=96, input_height=64)
        try:
            for seq, timestamp, color in samples:
                frame = np.full((64, 96, 3), color, dtype=np.uint8)
                self.assertTrue(recorder.submit(frame, seq, timestamp))
        finally:
            path = recorder.stop()
        self.assertIsNotNone(path, recorder.diagnostics())
        return path

    def test_correct_frame_at_fractional_offset_and_unrelated_file_survives(self):
        unrelated = self.directory / "someone-elses-short-recording.mkv"
        unrelated.write_bytes(b"not owned by this app")
        path = self.play([(0, 100.0, (255, 0, 0)), (1, 100.25, (0, 255, 0)),
                          (2, 100.5, (0, 0, 255))])
        self.assertEqual(unrelated.read_bytes(), b"not owned by this app")
        sidecar = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["source"], "obs")
        report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=1)
        self.assertEqual(report["status"], "ok", report)
        self.assertEqual(report["frames"][0]["frame_seq"], 1)
        self.assertEqual(report["frames"][0]["captured_at"], 100.25)
        red, green, blue = Image.open(io.BytesIO(images[0])).getpixel((40, 30))
        self.assertGreater(green, max(red, blue) + 100)

    def test_capture_gap_never_reads_a_frame_from_the_wrong_side(self):
        self.play([(0, 100.0, (255, 0, 0)), (1, 100.25, (255, 0, 0)),
                   (12, 103.0, (0, 255, 0)), (13, 103.25, (0, 255, 0))])
        self.assertEqual(len(list(self.directory.glob("*.mkv"))), 2)
        report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=5)
        self.assertEqual((report["status"], images), ("gap", []))
        report, images = review_recording(self.directory, utc_time=103.0, count=2)
        self.assertEqual(report["status"], "ok", report)
        self.assertEqual(len(images), 2)
        self.assertEqual([entry["frame_seq"] for entry in report["frames"]], [12, 13])

    def test_rejects_identifier_with_path_or_glob(self):
        report, images = review_recording(self.directory, capture_id="../*", frame_seq=0)
        self.assertEqual((report["status"], images), ("invalid_request", []))

    def test_retention_only_expires_completed_managed_recording(self):
        path = self.play([(0, 100.0, (0, 255, 0)), (1, 100.25, (0, 255, 0))])
        unrelated = self.directory / "keep.mkv"
        unrelated.write_bytes(b"unrelated")
        self.assertEqual(prune_completed(self.directory, before=90.0), 0)
        self.assertTrue(path.exists())
        self.assertEqual(prune_completed(self.directory, before=110.0), 1)
        self.assertFalse(path.exists())
        self.assertTrue(unrelated.exists())
        report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=0)
        self.assertEqual((report["status"], images), ("expired", []))

    def test_normal_capture_jitter_does_not_lose_frames(self):
        path = self.play([(0, 100.0, (255, 0, 0)), (1, 100.24, (0, 255, 0)),
                          (2, 100.51, (0, 0, 255))])
        meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual([item[0] for item in meta["frames"]], [0, 1, 2])

    def test_wall_clock_step_creates_an_explicit_archive_boundary(self):
        recorder = Recorder(self.directory, 64, 4, capture_id="obs-fixture", source="obs",
                            width=96, input_height=64)
        frame = np.zeros((64, 96, 3), dtype=np.uint8)
        try:
            for seq, timestamp in enumerate((100.0, 100.25, 300.0, 300.25)):
                self.assertTrue(recorder.submit(frame, seq, timestamp, monotonic_ns=seq * 250_000_000))
        finally:
            recorder.stop()
        report, frames = review_recording(self.directory, utc_time=150)
        self.assertEqual((report["status"], frames), ("gap", []))

    def test_indexed_replay_follows_normal_segment_rollover(self):
        with patch("dsh_live_watch.sources.recorder.SEGMENT_SECONDS", 1):
            self.play([(index, 100 + index / 4, (0, 255, 0)) for index in range(7)])
        report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=3, count=3)
        self.assertEqual(report["status"], "ok", report)
        self.assertEqual(len(images), 3)
        self.assertEqual([item["frame_seq"] for item in report["frames"]], [3, 4, 5])
        self.assertNotEqual(report["frames"][0]["segment"], report["frames"][1]["segment"])

    def test_transient_manifest_sharing_conflict_does_not_stop_recording(self):
        original_replace = Path.replace
        blocked_once = False

        def replace_with_contention(path, target):
            nonlocal blocked_once
            if not blocked_once and path.name.endswith(".json.tmp"):
                blocked_once = True
                raise PermissionError("another process is still reading the manifest")
            return original_replace(path, target)

        with patch.object(Path, "replace", replace_with_contention):
            self.play([(0, 100.0, (255, 0, 0)), (1, 100.25, (0, 255, 0)),
                       (2, 100.5, (0, 0, 255))])
        self.assertTrue(blocked_once)
        report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=1)
        self.assertEqual(report["status"], "ok", report)
        self.assertEqual(len(images), 1)

    def test_replay_reads_confirmed_frames_while_recording(self):
        recorder = Recorder(self.directory, 64, 4, capture_id="obs-fixture", source="obs",
                            width=96, input_height=64)
        try:
            for index in range(8):
                color = (0, 255, 0) if index == 1 else (0, 0, 255)
                recorder.submit(np.full((64, 96, 3), color, dtype=np.uint8), index, 100 + index / 4)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                report, images = review_recording(self.directory, capture_id="obs-fixture", frame_seq=1)
                if report["status"] == "ok":
                    break
                time.sleep(0.05)
            self.assertTrue(recorder.alive, recorder.diagnostics())
            self.assertEqual(report["status"], "ok", report)
            red, green, blue = Image.open(io.BytesIO(images[0])).getpixel((40, 30))
            self.assertGreater(green, max(red, blue) + 100)
        finally:
            recorder.stop()


if __name__ == "__main__":
    unittest.main()
