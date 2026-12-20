#!/usr/bin/env python3
"""Write the short system sounds as 16-bit mono WAV files.

  beep.py power_off OUT.wav     three falling tones
  beep.py low_power OUT.wav     two short beeps

SPDX-License-Identifier: MIT
"""
import math
import struct
import sys
import wave

RATE = 24000
LEVEL = 0.45
FADE = 0.008                    # seconds of fade-in and fade-out on each tone

SOUNDS = {                      # (frequency in Hz or 0 for silence, seconds)
    'power_off': [(880, 0.12), (0, 0.03), (660, 0.12), (0, 0.03), (440, 0.25), (0, 0.15)],
    'low_power': [(1000, 0.10), (0, 0.08), (1000, 0.10), (0, 0.15)],
}


def samples(parts):
    for freq, secs in parts:
        n = int(RATE * secs)
        fade = int(RATE * FADE)
        for i in range(n):
            if not freq:
                yield 0
                continue
            env = min(1.0, i / fade, (n - 1 - i) / fade)
            yield int(32767 * LEVEL * env * math.sin(2 * math.pi * freq * i / RATE))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in SOUNDS:
        raise SystemExit(__doc__)
    data = b''.join(struct.pack('<h', s) for s in samples(SOUNDS[sys.argv[1]]))
    with wave.open(sys.argv[2], 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data)


if __name__ == '__main__':
    main()
