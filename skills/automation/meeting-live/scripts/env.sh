#!/usr/bin/env bash
# Every machine-specific path for meeting-live. On another computer, change only this file
# (or set the variables before calling). references/setup.md says what goes in each place.

# Models, voice profiles and recordings: the Koyal model in models/, voices/profiles.npz, live/.
export KOYAL_ROOT=${KOYAL_ROOT:-$HOME/koyal-ml-120m}
# The Python 3.10 environment with NeMo and PyTorch, plus its caches. Kept on Linux storage:
# thousands of small files install very slowly on a Windows drive.
export KOYAL_RUNTIME_ROOT=${KOYAL_RUNTIME_ROOT:-$HOME/.local/share/koyal-ml-120m}
# English: a Python 3.12 environment with onnxruntime, and the Fluid Speech Mini model folder.
export FLUID_PYTHON=${FLUID_PYTHON:-$HOME/.agent-video-vision/venv/bin/python}
export FLUID_MODEL=${FLUID_MODEL:-$HOME/.agent-video-vision/models/fluid-speech-mini-onnx}
# Windows Python with PyAudioWPatch, which records what the speakers play.
export WINDOWS_PYTHON=${WINDOWS_PYTHON:-/mnt/c/Users/$USER/AppData/Local/Programs/Python/Python312/python.exe}

export HF_HOME="$KOYAL_ROOT/cache/huggingface"
export UV_CACHE_DIR="$KOYAL_RUNTIME_ROOT/cache/uv"
export PIP_CACHE_DIR="$KOYAL_RUNTIME_ROOT/cache/pip"
export TORCH_HOME="$KOYAL_RUNTIME_ROOT/cache/torch"
export XDG_CACHE_HOME="$KOYAL_RUNTIME_ROOT/cache"
export TMPDIR="$KOYAL_RUNTIME_ROOT/tmp"
export PYTHONPYCACHEPREFIX="$KOYAL_RUNTIME_ROOT/cache/pycache"
export NUMBA_CACHE_DIR="$KOYAL_RUNTIME_ROOT/cache/numba"
export MPLCONFIGDIR="$KOYAL_RUNTIME_ROOT/cache/matplotlib"
export NEMO_CACHE_DIR="$KOYAL_RUNTIME_ROOT/cache/nemo"
export UV_LINK_MODE=hardlink
export TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=6
export MKL_NUM_THREADS=6
export HF_HUB_DISABLE_TELEMETRY=1
export PATH="$KOYAL_RUNTIME_ROOT/runtime/bin:$PATH"
mkdir -p "$TMPDIR"
