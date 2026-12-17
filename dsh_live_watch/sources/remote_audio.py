"""Read the current Windows user's Personal-TTS split ring without opening a LAN port."""
import mmap
import struct
import time

import numpy as np

NAME = r'Local\PersonalTTS.Tracks.v1'
SIZE, COUNT = 3840, 25
SLOT = SIZE + 8
HEADER = struct.Struct('<QQd')
TOTAL = HEADER.size + COUNT * SLOT


def blocks(current, track='tts_mic'):
    """Yield 100 ms mono blocks or None when disconnected. Never replay an old session."""
    with mmap.mmap(-1, TOTAL, tagname=NAME) as ring:
        previous = cursor = 0
        pending = bytearray()
        while current():
            epoch, seq, stamp = HEADER.unpack_from(ring)
            if not epoch or not seq or not 0 <= time.monotonic() - stamp < .55:
                previous = 0
                pending.clear()
                yield None
                time.sleep(.1)
                continue
            if epoch != previous or seq - cursor > 12 or cursor > seq:
                pending.clear()
                if previous:
                    yield None
                previous, cursor = epoch, seq - 1
            if cursor == seq:
                time.sleep(.006)
                continue
            cursor += 1
            start = HEADER.size + (cursor % COUNT) * SLOT
            chunk = ring[start:start + SLOT]
            if (struct.unpack_from('<Q', chunk)[0] != cursor
                    or struct.unpack_from('<Q', ring, start)[0] != cursor
                    or HEADER.unpack_from(ring)[0] != epoch):
                previous = 0
                pending.clear()
                yield None
                continue
            offset = 8 if track == 'tts_mic' else 1928
            pending.extend(chunk[offset:offset + 1920])
            if len(pending) == 9600:
                samples = np.frombuffer(pending, '<i2').reshape(-1, 3).mean(axis=1)
                pending.clear()
                yield samples.astype('<i2').tobytes()

