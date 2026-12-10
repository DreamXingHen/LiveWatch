from io import BytesIO
from queue import Queue
from threading import Event
import time
import unittest
from unittest.mock import patch
import wave

import numpy as np

from dsh_live_watch.config import Settings
from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.sources.recorded_wake import make_sample
from dsh_live_watch.sources.voice import BLOCK_BYTES, RATE, UtteranceBuffer, VoiceInput, WakeGate
from dsh_live_watch.sources.wake_words import keyword_tokens


class VoiceTests(unittest.TestCase):
    def test_homophones_share_acoustic_tokens_and_other_words_differ(self):
        self.assertEqual(keyword_tokens('小助手'), keyword_tokens('晓助手'))
        self.assertNotEqual(keyword_tokens('小助手'), keyword_tokens('小助理'))
        self.assertGreater(len(keyword_tokens('Hey Siri')), 2)

    def test_gate_forwards_only_audio_after_the_wake_boundary(self):
        with patch('dsh_live_watch.sources.voice.PhoneticWakeWords'):
            gate = WakeGate(('小助手',), {})
        wake = np.full(BLOCK_BYTES // 2, 10000, dtype='<i2').tobytes()
        speech = np.full(BLOCK_BYTES // 2, 1500, dtype='<i2').tobytes()
        silence = bytes(BLOCK_BYTES)
        with patch.object(gate, '_listen', return_value=(None, 0)):
            for block in [speech] * 3 + [silence] * 5:
                self.assertEqual(gate.feed(block), (None, None, False))
        with patch.object(gate, '_listen', return_value=('小助手', gate.position + BLOCK_BYTES // 2)):
            self.assertEqual(gate.feed(wake), ('小助手', None, False))
        results = [gate.feed(block) for block in [speech] * 3 + [silence] * 5]
        with wave.open(BytesIO(results[-1][1])) as wav:
            self.assertTrue(wav.readframes(wav.getnframes()).startswith(speech))
            self.assertFalse(gate.command)

    def test_config_preserves_old_settings_and_long_wake_word_lists(self):
        defaults = Settings()
        self.assertEqual(Settings.from_dict({'voice_wake_word': '小助手'}).voice_wake_word, '小助手')
        self.assertEqual(Settings.from_dict({'voice_wake_word': ' / ／ '}).voice_wake_word,
                         defaults.voice_wake_word)
        aliases = '/'.join(f'第{index}个唤醒短语' for index in range(8))
        self.assertGreater(len(aliases), 40)
        self.assertEqual(Settings.from_dict({'voice_wake_word': aliases}).voice_wake_word, aliases)

    def test_recorded_wake_stays_listening_during_continuous_audio(self):
        block = BLOCK_BYTES // 2
        phase = np.arange(block) * (2 * np.pi / RATE)
        wake = b''.join((12000 * np.sin(phase * frequency)).astype('<i2').tobytes()
                        for frequency in (470, 625, 780, 340, 510, 975, 630, 415))
        sample = make_sample(wake)
        gate = WakeGate(('录音词',), {'录音词': [sample, sample]})
        noise = (450 * np.sin(phase * 375)).astype('<i2').tobytes()
        for _ in range(45):
            self.assertIsNone(gate.feed(noise)[0])
        words = [gate.feed(wake[start:start + BLOCK_BYTES])[0]
                 for start in range(0, len(wake), BLOCK_BYTES)]
        words.extend(gate.feed(bytes(BLOCK_BYTES))[0] for _ in range(2))
        self.assertEqual([word for word in words if word], ['录音词'])

    def test_audio_segments_have_valid_wav_and_reject_short_noise(self):
        silence = bytes(BLOCK_BYTES)
        audible = np.full(BLOCK_BYTES // 2, 1500, dtype='<i2').tobytes()
        segment = UtteranceBuffer()
        for block in [audible] + [silence] * 5:
            self.assertIsNone(segment.feed(block))
        audio = [segment.feed(block) for block in [audible] * 3 + [silence] * 5][-1]
        with wave.open(BytesIO(audio)) as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, RATE))
            self.assertGreater(wav.getnframes(), RATE // 2)

    def test_transcriber_only_starts_after_the_acoustic_gate_yields_a_command(self):
        state = AppState()
        voice = VoiceInput(state)
        results = Queue()
        listening = Event()
        release = Event()

        def capture(run, device, gate):
            listening.set()
            if not release.wait(2):
                return
            with voice._ready:
                run.clips.append((time.monotonic(), b'question'))
                voice._ready.notify()

        with patch('dsh_live_watch.sources.voice.MandarinTranscriber') as provider, \
                patch('dsh_live_watch.sources.voice.WakeGate'), \
                patch.object(voice, '_capture', side_effect=capture):
            provider.return_value.transcribe.return_value = '帮我看看画面'
            voice.start('fixture', '小助手/晓助手', lambda run, text: results.put((run, text)))
            self.addCleanup(voice.stop)
            self.assertTrue(listening.wait(2))
            provider.assert_not_called()
            release.set()
            run, text = results.get(timeout=2)
            self.assertEqual(text, '帮我看看画面')
            self.assertEqual(state.snapshot()['voice']['detail'], '已识别：帮我看看画面')
            provider.return_value.transcribe.assert_called_once_with(b'question')
            voice.stop()
            self.assertFalse(voice.is_current(run))

    def test_resident_transcriber_loads_while_idle_and_survives_capture_restart(self):
        state = AppState()
        voice = VoiceInput(state)
        results = Queue()
        self.addCleanup(voice.stop)
        self.addCleanup(voice.set_asr_resident, False)

        def capture(run, device, gate):
            with voice._ready:
                run.clips.append((time.monotonic(), b'question'))
                voice._ready.notify_all()

        with patch('dsh_live_watch.sources.voice.MandarinTranscriber') as provider, \
                patch('dsh_live_watch.sources.voice.WakeGate'), patch.object(voice, '_capture', side_effect=capture):
            provider.return_value.transcribe.return_value = '帮我看看画面'
            voice.set_asr_resident(True)
            with voice._ready:
                self.assertTrue(voice._ready.wait_for(lambda: state.snapshot()['voice']['asr_status'] == 'ready', timeout=2))
            self.assertIsNone(voice._run)
            provider.return_value.transcribe.assert_not_called()
            for _ in range(2):
                voice.start('fixture', '小助手', lambda run, text: results.put(text))
                self.assertEqual(results.get(timeout=2), '帮我看看画面')
                voice.stop()
                self.assertEqual(state.snapshot()['voice']['asr_status'], 'ready')
            provider.assert_called_once()
            self.assertEqual(provider.return_value.transcribe.call_count, 2)
            voice.set_asr_resident(False)
            self.assertEqual(state.snapshot()['voice']['asr_status'], 'idle')

    def test_turning_off_an_inflight_preload_does_not_publish_it_as_resident(self):
        state = AppState()
        voice = VoiceInput(state)
        started = Event()
        release = Event()

        def load():
            started.set()
            release.wait(2)
            return object()

        with patch('dsh_live_watch.sources.voice.MandarinTranscriber', side_effect=load):
            voice.set_asr_resident(True)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(state.snapshot()['voice']['asr_status'], 'loading')
                voice.set_asr_resident(False)
            finally:
                release.set()
            with voice._ready:
                self.assertTrue(voice._ready.wait_for(lambda: voice._loading is None, timeout=2))
            self.assertFalse(state.snapshot()['voice']['asr_resident'])
            self.assertEqual(state.snapshot()['voice']['asr_status'], 'idle')
