from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from dsh_live_watch.config import Settings
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.runtime.storage import Storage
from dsh_live_watch.sources.presets import load_presets


class CaptureFixture:
    source_is_file = False

    def __init__(self, width, height, fps, **options):
        self.engine = options['engine']
        self.options = options
        self.frame = np.zeros((height, width, 3), np.uint8)
        self.stopped = threading.Event()

    def frames(self):
        yield self.frame, 0, 0.0
        if self.engine != 'ddagrab':
            self.stopped.wait(2)

    def stop(self):
        self.stopped.set()

    def stderr_tail(self):
        return ''


class RecordingSink:
    codec = 'fixture'
    alive = True
    bytes_written = 0
    gaps = 0
    path = None

    def __init__(self, *args, **kwargs):
        self.source = kwargs['source']
        self.frame_received = threading.Event()

    def submit(self, frame, seq, timestamp, **kwargs):
        self.frame = frame
        self.frame_received.set()
        return True

    def stop(self):
        return None


class SessionTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.store = Storage(self.root / 'history.db')

    def test_obs_recorder_receives_same_frames_as_capture(self):
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture), \
                patch('dsh_live_watch.runtime.session.Recorder', RecordingSink):
            session = Session(Settings(source='obs', cold_backup_dir=str(self.root)), AppState(),
                              storage=self.store)
            self.addCleanup(session.close)
            session.start()
            self.assertEqual(session.source.engine, 'obs')
            self.assertEqual(session.recorder.source, 'obs')
            self.assertTrue(session.recorder.frame_received.wait(1))
            self.assertIs(session.recorder.frame, session.source.frame)

    def test_recording_fps_change_reconfigures_recorder_without_reopening_input(self):
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture), \
                patch('dsh_live_watch.runtime.session.Recorder', RecordingSink):
            settings = Settings(source='obs', fps=20, cold_backup_fps=10,
                                cold_backup_dir=str(self.root))
            session = Session(settings, AppState(), storage=self.store)
            self.addCleanup(session.close)
            session.start()
            before_source, before_recorder = session.source, session.recorder
            session.apply_settings(replace(settings, cold_backup_fps=15))
            self.assertIs(session.source, before_source)
            self.assertIsNot(session.recorder, before_recorder)
            self.assertEqual(session.settings.cold_backup_fps, 15)

    def test_saving_settings_after_stopping_does_not_restart_capture(self):
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture):
            settings = Settings(source='obs', cold_backup=False)
            state = AppState()
            session = Session(settings, state)
            self.addCleanup(session.close)
            session.start()
            source = session.source
            session.set_paused(True)
            session.stop()
            self.assertTrue(source.stopped.is_set())
            self.assertIsNone(session.source)
            self.assertEqual(state.snapshot()['capture']['status'], 'idle')
            session.apply_settings(replace(settings, resolution='1080p'))
            self.assertIsNone(session.source)
            session.start()
            self.assertIsNotNone(session.source)
            self.assertFalse(session.paused)

    def test_mcp_only_controls_voice_question_delivery(self):
        settings = Settings(source='obs', cold_backup=False, voice_enabled=True, mcp_enabled=False)
        session = Session(settings, AppState(), storage=self.store)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture), \
                patch.object(session.voice, 'start') as start_voice, \
                patch.object(session.voice, 'is_current', return_value=True), \
                patch.object(session, 'ask') as ask:
            session.start()
            start_voice.assert_called_once()
            callback = start_voice.call_args.args[2]
            callback(object(), '看看画面')
            ask.assert_not_called()
            session.apply_settings(replace(settings, mcp_enabled=True))
            start_voice.assert_called_once()
            callback(object(), '看看画面')
            ask.assert_called_once_with('看看画面')
            session.stop()
            callback(object(), '这条过期')
            ask.assert_called_once_with('看看画面')

    def test_changing_voice_source_restarts_voice_without_restarting_video(self):
        settings = Settings(source='obs', cold_backup=False, voice_enabled=True, voice_device='Cable')
        session = Session(settings, AppState(), storage=self.store)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture), \
                patch.object(session.voice, 'start') as start_voice:
            session.start()
            video = session.source
            self.assertIsNone(start_voice.call_args.kwargs['application'])
            session.apply_settings(replace(settings, voice_source='application', voice_application='obs64.exe'))
            self.assertIs(session.source, video)
            self.assertEqual(start_voice.call_args.kwargs['application'], 'obs64.exe')
            session.apply_settings(replace(settings, voice_source='system'))
            self.assertIs(session.source, video)
            self.assertTrue(start_voice.call_args.kwargs['system'])
            self.assertIsNone(start_voice.call_args.kwargs['application'])
            session.apply_settings(settings)
            self.assertIs(session.source, video)
            self.assertIsNone(start_voice.call_args.kwargs['application'])
            self.assertEqual(start_voice.call_args.args[0], 'Cable')

    def test_ddagrab_interrupt_falls_back_and_stop_cancels_restart(self):
        with patch('dsh_live_watch.runtime.session.CaptureSource', CaptureFixture), \
                patch('dsh_live_watch.runtime.session.probe_ddagrab', return_value={'ok': True}):
            session = Session(Settings(cold_backup=False), AppState(), storage=self.store)
            self.addCleanup(session.close)
            session.start()
            end = time.monotonic() + 2
            source = session.source
            while (source is None or source.engine != 'gdigrab') and time.monotonic() < end:
                time.sleep(0.02)
                source = session.source
            self.assertIsNotNone(source)
            self.assertEqual(source.engine, 'gdigrab')
            session.stop()
            self.assertIsNone(session.source)

    def test_invalid_roi_is_discarded_without_discarding_valid_one(self):
        (self.root / 'preset.json').write_text('''{
          "game":"game", "process":"Game.exe", "roi":[
            {"name":"bad", "rect":[0.1,0.1,0.2,"bad"]},
            {"name":"ok", "rect":[0.2,0.1,0.2,0.1]}
          ]}''', encoding='utf-8')
        self.assertEqual([r['name'] for r in load_presets(str(self.root))[0]['roi']], ['ok'])
