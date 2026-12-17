import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import numpy as np

from dsh_live_watch.config import Settings
from dsh_live_watch.core.events import FrameRef, Observation
from dsh_live_watch.core.routing import RoutingPolicy, ModelAssessment
from dsh_live_watch.runtime.session import Session
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.runtime.storage import Storage
from dsh_live_watch.sources.voice import VoiceInput
from dsh_live_watch.sources.speech_filter import SpeechBuffer, VAD_PATH
from dsh_live_watch.wake.bridge import WakeBridge


class CompanionTests(unittest.TestCase):
    def test_local_and_quiet_never_route_automatic_events_to_agent(self):
        obs = Observation(FrameRef("c", "srt", 1, 1), {}, [])
        result = ModelAssessment("deep", 9, "挑战成功", "", "success")
        for mode, expected in [('auto', 'deep'), ('local', 'fast'), ('quiet', 'silent')]:
            policy = RoutingPolicy()
            policy.mode = mode
            outcome = policy.decide(obs, result, now=5)
            self.assertEqual(outcome.route, expected)
            if mode == 'local':
                self.assertEqual(outcome.reply, '挑战成功')
                self.assertEqual(policy.decide(obs, result, now=6).route, 'silent')

    def test_captured_frames_are_attached_to_question_after_delay(self):
        with TemporaryDirectory() as directory:
            store = Storage(Path(directory) / 'test.db')
            session = Session(Settings(reaction_mode='local'), AppState(), storage=store)
            self.addCleanup(session.close)
            frames = [(FrameRef('c', 'srt', i, 10+i), None, np.full((50, 80, 3), i*80, np.uint8))
                      for i in range(3)]
            session._ask_voice('刚才发生了什么', (frames[:2], frames[2:]))
            task = store.claim('fixture')
            self.assertEqual(task['event']['frame_offsets_ms'], [-1000, 0, 1000])
            self.assertEqual(task['event']['frame_seq'], 1)
            self.assertTrue(task['storyboard'].startswith(bytes([255, 216])))
            session._ask_voice('现在几点', ((), ()))
            task = store.claim('fixture')
            self.assertIsNone(task['storyboard'])
            self.assertEqual(task['event']['source'], 'voice')
            bridge = WakeBridge.__new__(WakeBridge)
            self.assertIn('现在几点', bridge._build_prompt(task))

    def test_mismatch_skips_transcription_and_delivery(self):
        state = AppState()
        voice = VoiceInput(state)
        self.addCleanup(voice.stop)

        def capture(run, device, gate):
            with voice._ready:
                run.clips.append((time.monotonic(), b'pcm'))
                voice._ready.notify_all()

        with patch('dsh_live_watch.sources.voice.WakeGate'), patch.object(voice, '_capture', capture), \
                patch('dsh_live_watch.sources.speech_filter.SpeechBuffer'), \
                patch('dsh_live_watch.sources.speech_filter.Speaker') as speaker, \
                patch('dsh_live_watch.sources.voice.MandarinTranscriber') as transcriber:
            speaker.return_value.score.return_value = .19
            delivered = []
            voice.start('', '助手', lambda *args: delivered.append(args), verify=True, similarity=.45)
            deadline = time.monotonic() + 2
            while '已忽略' not in state.snapshot()['voice']['detail'] and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIn('已忽略', state.snapshot()['voice']['detail'])
            transcriber.assert_not_called()
            self.assertFalse(delivered)

    @unittest.skipUnless(VAD_PATH.is_file(), 'optional Silero model')
    def test_continuous_tone_is_not_a_command(self):
        vad = SpeechBuffer()
        tone = (np.sin(np.arange(1600)*2*np.pi*375/16000)*500).astype('<i2').tobytes()
        for _ in range(90):
            self.assertIsNone(vad.feed(tone))

    def test_new_settings_round_trip(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from dsh_live_watch.ui.settings_panel import SettingsPanel
        app = QApplication.instance() or QApplication([])
        settings = Settings.from_dict(dict(source='srt', srt_port=19800, voice_source='tts_mic',
                                            voice_test=True, voice_independent=True, reaction_mode='local'))
        panel = SettingsPanel(settings)
        self.addCleanup(panel.close)
        result = panel.read(settings)
        self.assertTrue(result.voice_independent and result.voice_test)
        self.assertEqual((result.source, result.srt_port, result.voice_source, result.reaction_mode),
                         ('srt', 19800, 'tts_mic', 'local'))
        panel.verify.setChecked(True)
        with self.assertRaisesRegex(ValueError, '登记'):
            panel.read(result)
        app.processEvents()

    def test_voice_tab_explains_active_speaker_filter_and_restores_vad(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from dsh_live_watch.ui.settings_panel import SettingsPanel
        app = QApplication.instance() or QApplication([])
        settings = Settings(voice_vad=False, voice_source='tts_mic', voice_profile=[.05]*192)
        panel = SettingsPanel(settings)
        self.addCleanup(panel.close)
        index = next(i for i in range(panel.count()) if panel.tabText(i) == '语音')
        self.assertTrue(panel.widget(index).isAncestorOf(panel.voice_source))
        self.assertTrue(panel.profile_button.isEnabled())
        self.assertFalse(panel.similarity.isEnabled())
        panel.verify.setChecked(True)
        self.assertTrue(panel.similarity.isEnabled())
        self.assertTrue(panel.vad.isChecked())
        self.assertFalse(panel.vad.isEnabled())
        self.assertFalse(panel.read(settings).voice_vad)
        panel.voice_source.setCurrentIndex(panel.voice_source.findData('tts_playback'))
        self.assertFalse(panel.profile_button.isEnabled())
        panel.clear_profile.click()
        self.assertFalse(panel.verify.isChecked())
        self.assertFalse(panel.vad.isChecked())
        self.assertTrue(panel.vad.isEnabled())
        self.assertEqual(panel.read(settings).voice_profile, [])
        app.processEvents()
