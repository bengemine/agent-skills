"""English speech to text with Fluid Speech Mini, kept loaded between clips.

Runs in a Python 3.12 environment (the onnxruntime build for the model's 2-bit weights needs 3.12).
fluid_speech_transcribe.py, beside this file, is the model loader from agent-video-vision. Reads one 16 kHz mono WAV path per line on stdin and writes
one JSON line per clip: [[word, start seconds], ...].
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fluid_speech_transcribe as fluid  # noqa: E402

model = fluid.Model(sys.argv[1], threads=6)
for line in sys.stdin:
  try:
    words = model.transcribe(fluid.load_audio(line.strip(), model.cfg['sampling_rate']))
    print(json.dumps([[w, round(float(s), 3)] for w, s in words]), flush=True)
  except Exception as error:
    print(json.dumps({'error': str(error)}), flush=True)
