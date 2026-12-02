from io import BytesIO
from queue import Queue
import time
import unittest
from unittest.mock import patch
import wave

import numpy as np

from dsh_live_watch.runtime.state import AppState
from dsh_live_watch.sources.voice import BLOCK_BYTES, RATE, UtteranceBuffer, VoiceInput, voice_question


class VoiceTests(unittest.TestCase):
    def test_voice_question_requires_the_wake_word_as_a_prefix(self):
        self.assertEqual(voice_question('小助手，看看这是什么。', '小助手'), '看看这是什么')
        self.assertIsNone(voice_question('我刚才叫了小助手', '小助手'))
        self.assertIsNone(voice_question('小助手。', '小助手'))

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

    def test_transcription_wakes_locally_and_passes_the_follow_up_once(self):
        state = AppState()
        voice = VoiceInput(state)
        results = Queue()

        def capture(run, device):
            with voice._ready:
                for audio in (b'wake', b'question'):
                    run.clips.append((time.monotonic(), audio))
                voice._ready.notify()

        with patch('dsh_live_watch.sources.voice.MandarinTranscriber') as provider, \
                patch.object(voice, '_capture', side_effect=capture):
            provider.return_value.transcribe.side_effect = ['小助手', '帮我看看画面']
            voice.start('fixture', '小助手', lambda run, text: results.put((run, text)))
            self.addCleanup(voice.stop)
            run, text = results.get(timeout=2)
            self.assertEqual(text, '帮我看看画面')
            self.assertEqual(state.snapshot()['voice']['detail'], '已识别：帮我看看画面')
            self.assertEqual(provider.return_value.transcribe.call_count, 2)
            voice.stop()
            self.assertFalse(voice.is_current(run))
