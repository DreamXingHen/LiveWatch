"""Offline tests for the speech installer and its Qt controls."""
import hashlib
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from dsh_live_watch import environment_setup as setup
from dsh_live_watch import requirements_status as status
from dsh_live_watch.config import Settings
from dsh_live_watch.ui.settings_panel import SettingsPanel
from dsh_live_watch.ui import speech_setup


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / 'requirements-speech.txt').write_text('pypinyin==0.55.0\n')

    def test_only_matching_complete_base_is_attached(self):
        env = self.root / '.venv'
        exe = env / 'Scripts/python.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'x')
        site = env / 'Lib/site-packages'
        site.mkdir(parents=True)
        cfg = env / 'pyvenv.cfg'
        with patch.object(sys, 'path', list(sys.path)):
            cfg.write_text('version = 3.12.0\nhome = ' + str(self.root), encoding='utf-8')
            status.enable_speech_packages(self.root)
            self.assertNotIn(str(site), sys.path)
            cfg.write_text('version = 3.13.17\nhome = ' + str(self.root), encoding='utf-8')
            self.assertEqual(setup.venv_status(self.root)[0], 'broken')
            (self.root / 'python.exe').write_bytes(b'x')
            self.assertEqual(setup.venv_status(self.root)[0], 'incomplete')
            status.enable_speech_packages(self.root)
            status.enable_speech_packages(self.root)
            self.assertEqual(sys.path.count(str(site)), 1)
            with patch.object(status.importlib.util, 'find_spec', return_value=Mock(origin=str(site / 'x.py'))):
                self.assertIn('修复', status.issues(self.root)['语音环境'])

    def test_reject_invalid_download_and_reuse_verified_cache(self):
        result = io.BytesIO(b'bad')
        result.headers = {}
        with patch.object(setup.urllib.request, 'urlopen', return_value=result):
            with self.assertRaisesRegex(RuntimeError, '校验失败'):
                setup.download_installer(self.root)
        folder = self.root / '.setup'
        self.assertFalse(list(folder.glob('*.part')))
        path = folder / setup.PYTHON_INSTALLER_NAME
        path.write_bytes(b'valid')
        with patch.object(setup, 'PYTHON_SHA256', hashlib.sha256(b'valid').hexdigest()):
            self.assertEqual(setup.download_installer(self.root), path)
        options = setup.installer_command(path, self.root / 'runtime/python313')
        for arg in ('InstallAllUsers=0', 'PrependPath=0', 'AppendPath=0', 'Include_launcher=0'):
            self.assertIn(arg, options)

    def test_cancel_during_detection_never_downloads(self):
        stop = threading.Event()
        with patch.object(setup, 'find_official_python', side_effect=lambda _: stop.set()), \
                patch.object(setup, 'download_installer') as fetch:
            with self.assertRaises(setup.SetupCancelled):
                setup.setup_environment(self.root, cancel_event=stop)
            fetch.assert_not_called()

    def test_rebuild_keeps_old_files_and_uses_speech_requirements_only(self):
        old = self.root / '.venv'
        old.mkdir()
        (old / 'keep').write_bytes(b'keep')
        def run(cmd, **kw):
            if 'venv' in cmd:
                exe = old / 'Scripts/python.exe'
                exe.parent.mkdir(parents=True)
                exe.write_bytes(b'new')
        with patch.object(setup, 'venv_status', side_effect=[('broken', ''), ('ready', '')]), \
                patch.object(setup, 'find_official_python', return_value=None), \
                patch.object(setup, 'download_installer', return_value='installer'), \
                patch.object(setup, 'install_python', return_value='python.exe'), \
                patch.object(setup, 'run_streaming', side_effect=run) as commands:
            setup.setup_environment(self.root)
            self.assertEqual(commands.call_args_list[1].args[0][-1], str(self.root / 'requirements-speech.txt'))
            self.assertIn('KeywordSpotter', commands.call_args_list[2].args[0][-1])
            self.assertEqual([p.read_bytes() for p in self.root.glob('.setup/venv-backup-*/keep')], [b'keep'])

    def test_valid_environment_needs_no_network(self):
        with patch.object(setup, 'venv_status', return_value=('ready', '')), \
                patch.object(setup, '_valid_venv_python', return_value=True), \
                patch.object(setup, 'run_streaming') as run, \
                patch.object(setup, 'download_installer') as fetch:
            setup.setup_environment(self.root)
            run.assert_called_once()
            fetch.assert_not_called()

    def test_concurrent_install_is_rejected_and_lock_released(self):
        with patch.object(setup, '_prepare', side_effect=lambda root, **kw: setup.setup_environment(root)):
            with self.assertRaisesRegex(RuntimeError, '另一份'):
                setup.setup_environment(self.root)
        with patch.object(setup, '_prepare', return_value='ok'):
            self.assertEqual(setup.setup_environment(self.root), 'ok')


class SetupUiTests(unittest.TestCase):
    def test_window_close_waits_for_setup_worker(self):
        from dsh_live_watch.ui.main_window import MainWindow
        from dsh_live_watch.runtime.session import Session
        from dsh_live_watch.runtime.state import AppState
        app = QApplication.instance() or QApplication([])
        settings = Settings(mcp_enabled=False, cold_backup=False)
        state = AppState()
        session = Session(settings, state)
        self.addCleanup(session.close)
        def wait_for_stop(root, *, log, progress, cancel_event):
            cancel_event.wait(3)
            raise setup.SetupCancelled()
        with TemporaryDirectory() as directory, patch.object(speech_setup, 'ROOT', Path(directory)), \
                patch.object(QMessageBox, 'question', new=lambda *args: QMessageBox.Yes), \
                patch('dsh_live_watch.ui.main_window.save_settings') as save, \
                patch.object(speech_setup, 'setup_environment', side_effect=wait_for_stop):
            window = MainWindow(settings, session, state)
            window.show()
            widget = window.controls.speech_setup
            widget.start_button.click()
            window.close()
            self.assertTrue(window.isVisible())
            deadline = time.monotonic() + 5
            while window.isVisible() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertFalse(window.isVisible())
            self.assertIsNone(widget.worker)
            # A recording Mock of QMessageBox.question retains its parent window
            # until cyclic GC, which can run on a non-GUI worker.
            import weakref
            ref = weakref.ref(window)
            del widget, window
            app.processEvents()
            self.assertIsNone(ref())
            save.assert_called_once()

    def test_confirm_cancel_failure_retry_and_refresh(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory, patch.object(speech_setup, 'ROOT', Path(directory)), \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.No) as confirm, \
                patch.object(speech_setup, 'setup_environment') as prepare:
            panel = SettingsPanel(Settings())
            self.addCleanup(panel.close)
            widget = panel.speech_setup
            next(b for b in panel.findChildren(QPushButton) if b.text() == '准备语音环境').click()
            self.assertEqual(panel.tabText(panel.currentIndex()), '环境与模型')
            widget.start_button.click()
            prepare.assert_not_called()
            confirm.return_value = QMessageBox.Yes
            def run(root, *, log, progress, cancel_event):
                log('worker log')
                progress(75, 'working')
                if cancel_event.wait(.03):
                    raise setup.SetupCancelled()
            def wait():
                deadline = time.monotonic() + 4
                while widget.worker and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(.01)
                self.assertIsNone(widget.worker)
                self.assertTrue(widget.start_button.isEnabled())
                self.assertFalse(widget.stop_button.isEnabled())
            prepare.side_effect = run
            widget.start_button.click()
            widget.stop_button.click()
            wait()
            self.assertIn('停止', widget.info.text())
            prepare.side_effect = RuntimeError('offline')
            widget.start_button.click()
            wait()
            self.assertIn('offline', widget.log.toPlainText())
            prepare.side_effect = run
            widget.start_button.click()
            wait()
            self.assertEqual(widget.bar.value(), 100)
            self.assertIn('worker log', widget.log.toPlainText())
            self.assertIn('worker log', (Path(directory) / 'logs/environment.log').read_text('utf-8'))
