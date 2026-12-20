from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dsh_live_watch.config import load_settings, Settings
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.sources.voice import VoiceInput, _VoiceRun
from dsh_live_watch.ui.shortcuts import Shortcuts, parse


class DesktopTests(unittest.TestCase):
    def test_reopen_after_close_releases_settings_and_window(self):
        import os
        import weakref
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from dsh_live_watch.ui.main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        settings, state = Settings(mcp_enabled=False), AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.ui.main_window.save_settings'):
            for _ in range(3):
                window = MainWindow(settings, session, state)
                window.show()
                app.processEvents()
                references = weakref.ref(window), weakref.ref(window.controls)
                window.close()
                del window
                app.processEvents()
                for ref in references:
                    self.assertIsNone(ref())

    def test_corrupt_settings_backed_up(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            path.write_bytes(b'{')
            with patch('dsh_live_watch.config.config_path', return_value=path):
                notify = Mock()
                self.assertEqual(load_settings(notify), Settings())
                notify.assert_called_once()
            self.assertEqual(next(path.parent.glob('*.broken-*')).read_bytes(), b'{')

    def test_privacy_blocks_restart_and_independent_audio(self):
        s = Settings(voice_enabled=True, voice_independent=True)
        session = Session(s, AppState())
        self.addCleanup(session.close)
        session.voice = Mock()
        session.start_independent_voice()
        session.voice.start.assert_called_once()
        session.voice.reset_mock()
        with patch('dsh_live_watch.runtime.session.CaptureSource') as capture:
            session.set_private(True)
            session.start()
            session.restart()
            session.apply_settings(s)
            session.toggle_voice()
            session.voice.start.assert_not_called()
            capture.assert_not_called()
            session.set_private(False)
            session.voice.start.assert_called_once()
            session.toggle_voice()
            self.assertFalse(session.listening)

    def test_privacy_restores_only_active_capture_and_pause(self):
        session = Session(Settings(), AppState())
        self.addCleanup(session.close)
        run = session._run = Mock(reader=None, observer=None)
        run.finished.is_set.return_value = False
        run.recorder.stop.return_value = None
        recorder = run.recorder
        session.pipeline = Mock(paused=True)
        session.toggle_recording()
        recorder.stop.assert_called_once()
        run.source.stop.assert_not_called()
        session.set_private(True)
        run.source.stop.assert_called_once()
        with patch.object(session, '_start_locked') as start:
            session.set_private(False)
            start.assert_called_once_with(paused=True)

    def test_marker_discards_partial_command_and_resumes(self):
        voice = VoiceInput(AppState())
        run = voice._run = _VoiceRun(('小助手',))
        gate = Mock()
        gate.feed.return_value = (None, None, False)
        with patch('dsh_live_watch.sources.voice.speaking', side_effect=[True, True, False]):
            voice._feed(run, gate, '测试', [b'a', b'b', b'c'])
        gate.feed.assert_called_once_with(b'c')
        self.assertIsNone(gate.command)
        gate._reset_listening.assert_called_once()
        voice.stop()

    def test_invalid_and_occupied_shortcuts_keep_previous(self):
        keys = Shortcuts(123)
        with patch('dsh_live_watch.ui.shortcuts.user') as user:
            keys.apply({'privacy': 'Ctrl+Alt+P'})
            with self.assertRaises(ValueError):
                keys.apply({'privacy': 'Ctrl+Alt+P', 'voice': 'Alt+Ctrl+p'})
            user.RegisterHotKey.return_value = 0
            with self.assertRaises(ValueError):
                keys.apply({'privacy': 'Ctrl+Alt+Z'})
            self.assertIn(parse('Ctrl+Alt+P'), keys.active)
            keys.apply({})
            user.UnregisterHotKey.assert_called_once()
