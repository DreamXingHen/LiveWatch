import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from dsh_live_watch.app import App
from dsh_live_watch.config import Settings
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.ui.main_window import MainWindow


class MainWindowTests(unittest.TestCase):
    def test_app_start_does_not_attempt_a_saved_capture_source(self):
        settings = Settings(source='file', file_path='', mcp_enabled=False, cold_backup=False)
        with TemporaryDirectory() as directory, patch('dsh_live_watch.app.ROOT', Path(directory)):
            live = App(settings)
            try:
                live.start()
                self.assertEqual(live.state.snapshot()['capture']['status'], 'idle')
                self.assertIsNone(live.session.pipeline)
            finally:
                live.shutdown()

    def test_apply_saves_settings_from_all_tabs_together(self):
        app = QApplication.instance() or QApplication([])
        settings = Settings(mcp_enabled=False, cold_backup=False)
        state = AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.ui.main_window.save_settings') as save:
            window = MainWindow(settings, session, state)
            try:
                window.controls.source.setCurrentIndex(window.controls.source.findData('obs'))
                window.controls.resolution.setCurrentIndex(window.controls.resolution.findData('1080p'))
                window.controls.fps.setValue(5)
                window.controls.recording.setChecked(True)
                window.controls.record_fps.setValue(25)
                window.controls.mcp.setChecked(True)
                window.controls.port.setValue(18871)
                self.assertEqual(settings.source, 'desktop')
                window.btn_apply.click()
                until = time.monotonic() + 2
                while not window.btn_apply.isEnabled() and time.monotonic() < until:
                    app.processEvents()
                    time.sleep(0.01)
                save.assert_called_once()
                applied = save.call_args.args[0]
                self.assertIs(session.settings, applied)
                self.assertEqual((applied.source, applied.resolution, applied.fps), ('obs', '1080p', 5))
                self.assertEqual((applied.cold_backup, applied.cold_backup_fps), (True, 25))
                self.assertEqual((applied.mcp_enabled, applied.port), (True, 18871))
                self.assertIsNone(session.source)
                self.assertEqual(window.btn_capture.text(), '开始采集')
            finally:
                window.close()
    def test_closed_mcp_is_shown_as_disabled_even_when_socket_was_listening(self):
        app = QApplication.instance() or QApplication([])
        settings = Settings(mcp_enabled=False, cold_backup=False)
        state = AppState()
        state.set_mcp(status='listening', port=8791, detail='监听中')
        session = Session(settings, state)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.ui.main_window.save_settings'):
            window = MainWindow(settings, session, state)
            try:
                self.assertIn('已关闭', window.row_mcp.detail.text())
                self.assertNotIn('监听', window.row_mcp.detail.text())
            finally:
                window.close()

    def test_settings_report_model_state_and_save_asr_residency(self):
        app = QApplication.instance() or QApplication([])
        settings = Settings(mcp_enabled=False, cold_backup=False, vlm_enabled=True)
        state = AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.ui.main_window.save_settings'), \
                patch('dsh_live_watch.sources.voice.MandarinTranscriber'):
            window = MainWindow(settings, session, state)
            try:
                state.set_vlm(status='ready', inference_status='ok', last_ms=123, service_source='bundled')
                window._refresh()
                self.assertEqual(window.controls.vlm_status.text(), '推理正常 · 123 ms')
                self.assertIn('由 LiveWatch 启停', window.controls.vlm_owner.text())
                window.controls.asr_resident.setChecked(True)
                window.btn_apply.click()
                until = time.monotonic() + 2
                while (not window.btn_apply.isEnabled() or state.snapshot()['voice']['asr_status'] != 'ready') \
                        and time.monotonic() < until:
                    app.processEvents()
                    time.sleep(0.01)
                window._refresh()
                self.assertTrue(session.settings.voice_asr_resident)
                self.assertEqual(window.controls.asr_status.text(), '已加载 · 常驻')
            finally:
                window.close()

    def test_manual_start_reports_capture_failure_and_allows_retry(self):
        app = QApplication.instance() or QApplication([])
        settings = Settings(source='file', file_path='', cold_backup=False)
        state = AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        with patch('dsh_live_watch.ui.main_window.save_settings'), \
                patch.object(session, 'start', wraps=session.start) as start:
            window = MainWindow(settings, session, state)
            window.show()
            try:
                window.btn_capture.click()
                until = time.monotonic() + 2
                while not window.btn_apply.isEnabled() and time.monotonic() < until:
                    app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(start.call_count, 1)
                self.assertTrue(window.btn_apply.isEnabled())
                self.assertEqual(state.snapshot()['capture']['status'], 'error')
                self.assertEqual(window.btn_capture.text(), '开始采集')
            finally:
                window.close()

    def test_settings_report_external_model_after_bundled_startup_failure(self):
        app = QApplication.instance() or QApplication([])
        settings = Settings(mcp_enabled=False, cold_backup=False, vlm_enabled=True)
        state = AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        session.apply_vlm()
        state.set_vlm(service_source='bundled', service_error='缺少模型组件')
        with patch('dsh_live_watch.ui.main_window.save_settings'):
            window = MainWindow(settings, session, state)
            try:
                self.assertEqual(window.controls.vlm_status.text(), '随附模型启动失败 · 缺少模型组件')
                with patch.object(session.vlm, 'health', return_value=True), \
                        patch.object(session.vlm, 'check_inference', return_value=True):
                    session.refresh_vlm_health()
                window._refresh()
                self.assertTrue(window.controls.vlm_status.text().startswith('推理正常'))
                self.assertEqual(state.snapshot()['vlm']['service_error'], '')
                self.assertEqual(state.snapshot()['vlm']['service_source'], 'external')
            finally:
                window.close()
