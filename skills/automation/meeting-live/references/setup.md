# Setting up meeting-live on a new computer

The skill folder holds every script. A new computer needs the programs and models below, in the places `scripts/env.sh` names. Change the paths in `env.sh` if this computer keeps them somewhere else.

Tested on 5 November 2026: Windows 11 with WSL (Ubuntu), Intel Core 5 210H, 32 GB memory, no NVIDIA graphics card. Everything runs on the processor.

## 1. WSL programs

- `ffmpeg` (`sudo apt install ffmpeg`). It reads any audio or video format.
- `uv` (https://docs.astral.sh/uv/), to build the Python environments.

## 2. Malayalam: Koyal and the voice model (Python 3.10)

1. Build the environment on Linux storage, not on a Windows drive (thousands of small files install very slowly there):

   ```bash
   source scripts/env.sh
   uv venv --python 3.10 "$KOYAL_RUNTIME_ROOT/runtime"
   uv pip install --python "$KOYAL_RUNTIME_ROOT/runtime/bin/python" -r scripts/requirements.txt \
     --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \
     --default-index https://pypi.org/simple
   ```

   `requirements.txt` pins `nemo_toolkit[asr]==3.0.0`, `torch==2.8.0+cpu` and `torchaudio==2.8.0+cpu`.
2. Download Koyal (about 459 MB). It is a gated model: sign in at https://huggingface.co/adalat-ai/koyal-ml-120m-1.0, accept its terms, then run `hf auth login` in the environment and download `koyal-ml-120m-1.0.nemo` into `$KOYAL_ROOT/models/`. Check it against the SHA256 checksum on the model page.
3. The voice model (`nvidia/speakerverification_en_titanet_large`, about 100 MB) downloads by itself into `$KOYAL_ROOT/cache` the first time a meeting names speakers.

## 3. English: Fluid Speech Mini (Python 3.12)

Its 2-bit weights need onnxruntime 1.31 or newer, which needs Python 3.12. If agent-video-vision is set up, its environment and model already work: `env.sh` points there by default. Otherwise:

```bash
uv venv --python 3.12 ~/fluid-speech/venv
uv pip install --python ~/fluid-speech/venv/bin/python "onnxruntime>=1.31" numpy soundfile
hf download FluidVoice-Labs/fluid-speech-mini-onnx --local-dir ~/fluid-speech/model
```

Then set `FLUID_PYTHON` and `FLUID_MODEL` in `env.sh` to those two places. The model is about 302 MB, CC BY 4.0.

## 4. Windows: recording what the speakers play

Install Python 3.12 for Windows, then in a Windows terminal:

```
python -m pip install --user PyAudioWPatch
```

Set `WINDOWS_PYTHON` in `env.sh` to that `python.exe`, as a WSL path. `live_capture.py` records the default speakers and microphone. If the meeting plays through a different device, make it the Windows default first.

## 5. Voice profiles

`$KOYAL_ROOT/voices/profiles.npz` holds one voice sample set per person. It starts empty: in the first meetings each person shows as `New voice N` until named with `meeting_live.sh name`. Copy the file from another computer to keep the names. It is personal data about colleagues; keep it off shared drives.

Optional, Teams only: `teams_speakers.py` reads who is speaking from the coloured ring Teams draws around a tile, to collect first samples without naming by hand. It needs the full meeting window (not compact view) and, in Windows Python, `pip install --user uiautomation pillow numpy`. Run `python teams_speakers.py <live folder>\speakers.log` during a meeting, then pass `--speakers` with that log to `transcribe_long.py`. A ring is trusted only when it is lit alone: people in the same room light each other's rings.

## 6. Check

```bash
scripts/meeting_live.sh check         # prints READY when every section above is done
scripts/meeting_live.sh start ml 15   # play some Malayalam audio for 30 seconds
scripts/meeting_live.sh status        # lines should be above 0
scripts/meeting_live.sh stop          # prints the transcript path
```

`transcribe_long.py` also works on its own, for a saved recording of any length: `source scripts/env.sh && python scripts/transcribe_long.py [--language en] [--voices FILE] <audio or video file>`. It writes a `.txt` and a `.srt` beside the file.
