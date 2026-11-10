"""Create a quiet local chime to test Discord independently of YouTube."""
import array
import argparse
import math
import wave
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, default=Path('playlists/diagnostics/voice-test.wav'))
path = parser.parse_args().output
path.parent.mkdir(parents=True, exist_ok=True)
samples = array.array('h')
for index in range(48000 * 6):
    t = index / 48000
    phase = t % 1
    envelope = min(1, phase / 0.02, (1 - phase) / 0.1)
    value = int(3000 * envelope * math.sin(2 * math.pi * (440 if int(t) % 2 == 0 else 660) * t))
    samples.extend((value, value))
with wave.open(str(path), 'wb') as output:
    output.setnchannels(2)
    output.setsampwidth(2)
    output.setframerate(48000)
    output.writeframes(samples.tobytes())
print('Created quiet six-second stereo test chime')
