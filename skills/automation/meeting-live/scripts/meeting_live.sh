#!/usr/bin/env bash
# Live meeting transcription on this PC. Every message it prints is plain English; transcript text
# only ever goes to files.
#
#   check                           are the programs and models in place? (READY or MISSING lines)
#   start [ml|en] [piece seconds]   start recording and transcribing (default: ml, 15)
#   watch --to DIR [--every S]      one notice per batch of new lines, written to DIR/batch-N.txt
#   lines [--last N] --to FILE      write the last N lines (default: all) to FILE
#   name "New voice 1" "Full Name"  give a voice its real name
#   status                          what is running
#   stop                            finish the last piece, keep the transcript, delete the audio
set -uo pipefail

SCRIPTS=$(cd "$(dirname "$0")" && pwd)
source "$SCRIPTS/env.sh"
LIVE=$KOYAL_ROOT/live
VOICES=$KOYAL_ROOT/voices/profiles.npz
CURRENT=$LIVE/current

session() {
  [ -f "$CURRENT" ] || { echo "NO_SESSION: nothing has been started" >&2; exit 1; }
  cat "$CURRENT"
}

transcriber_running() { pgrep -f -- "--watch $1" > /dev/null; }

option() {  # option NAME DEFAULT ARGS...: value after --NAME
  local name=$1 default=$2; shift 2
  while [ $# -gt 0 ]; do
    [ "$1" = "--$name" ] && { echo "$2"; return; }
    shift
  done
  echo "$default"
}

case "${1:-}" in
  check)
    # Fast: finds packages without importing them. Each MISSING line names its setup.md section.
    missing=0
    need() { echo "MISSING: $1 (references/setup.md, section $2)"; missing=1; }
    has_modules() { [ -x "$1" ] && "$1" -c "import importlib.util, sys; sys.exit(not all(importlib.util.find_spec(m) for m in sys.argv[1:]))" "${@:2}" 2> /dev/null; }
    command -v ffmpeg > /dev/null || need "ffmpeg in WSL" 1
    has_modules "$KOYAL_RUNTIME_ROOT/runtime/bin/python" nemo torch sklearn soundfile || need "Python 3.10 environment with NeMo and PyTorch at $KOYAL_RUNTIME_ROOT/runtime" 2
    [ -f "$KOYAL_ROOT/models/koyal-ml-120m-1.0.nemo" ] || need "Koyal model at $KOYAL_ROOT/models/koyal-ml-120m-1.0.nemo" 2
    has_modules "$FLUID_PYTHON" onnxruntime numpy soundfile || need "English only: Python 3.12 environment with onnxruntime at $FLUID_PYTHON" 3
    [ -f "$FLUID_MODEL/encoder.onnx" ] || need "English only: Fluid Speech Mini model at $FLUID_MODEL" 3
    [ -x "$WINDOWS_PYTHON" ] && "$WINDOWS_PYTHON" -c "import pyaudiowpatch" 2> /dev/null || need "Windows Python with PyAudioWPatch at $WINDOWS_PYTHON" 4
    [ -f "$VOICES" ] || echo "NOTE: no voice profiles yet; speakers show as New voice N until named (section 5)"
    [ "$missing" = 0 ] && echo "READY"
    exit "$missing"
    ;;

  start)
    lang=${2:-ml}
    secs=${3:-15}
    if [ -f "$CURRENT" ] && [ ! -f "$(cat "$CURRENT")/DONE" ]; then
      echo "ALREADY_RUNNING: $(cat "$CURRENT"). Run stop first."
      exit 1
    fi
    dir=$LIVE/$(date +%Y%m%d-%H%M%S)
    mkdir -p "$dir"
    echo "$dir" > "$CURRENT"
    minutes=$(python3 -c "print($secs / 60)")
    setsid nohup "$WINDOWS_PYTHON" -u "$(wslpath -w "$SCRIPTS/live_capture.py")" "$(wslpath -w "$dir")" "$minutes" \
      > "$dir/capture.log" 2>&1 < /dev/null &
    setsid nohup python "$SCRIPTS/transcribe_long.py" --language "$lang" --voices "$VOICES" \
      --watch "$dir" > "$dir/lines.txt" 2> "$dir/transcriber.log" < /dev/null &
    echo "STARTED: language $lang, ${secs}-second pieces, folder $dir"
    ;;

  watch)
    dir=$(session) || exit 1
    to=$(option to "" "$@")
    every=$(option every 5 "$@")
    [ -n "$to" ] || { echo "Usage: watch --to DIR [--every S]"; exit 1; }
    mkdir -p "$to"
    # Resume where the last watch stopped, so a restart loses and repeats nothing.
    last=$(cat "$to/.last" 2>/dev/null || wc -l < "$dir/lines.txt")
    n=$(ls "$to"/batch-*.txt 2>/dev/null | wc -l)
    while true; do
      total=$(wc -l < "$dir/lines.txt")
      if [ "$total" -gt "$last" ]; then
        n=$((n + 1))
        sed -n "$((last + 1)),${total}p" "$dir/lines.txt" > "$to/batch-$n.txt"
        echo "batch $n: $((total - last)) new lines -> $to/batch-$n.txt"
        last=$total
        echo "$last" > "$to/.last"
      fi
      if grep -qE "Traceback|FAILED" "$dir/transcriber.log"; then
        echo "TRANSCRIBER_ERROR: see $dir/transcriber.log"
        exit 1
      fi
      if [ -f "$dir/DONE" ] && ! transcriber_running "$dir" && [ "$(wc -l < "$dir/lines.txt")" -eq "$last" ]; then
        echo "MEETING_ENDED: $(grep -m1 '^Ending:' "$dir/capture.log" | cut -c9-)"
        exit 0
      fi
      sleep "$every"
    done
    ;;

  lines)
    dir=$(session) || exit 1
    to=$(option to "" "$@")
    count=$(option last 0 "$@")
    [ -n "$to" ] || { echo "Usage: lines [--last N] --to FILE"; exit 1; }
    mkdir -p "$(dirname "$to")"
    if [ "$count" -gt 0 ]; then tail -n "$count" "$dir/lines.txt" > "$to"; else cp "$dir/lines.txt" "$to"; fi
    echo "$(wc -l < "$to") lines -> $to"
    ;;

  name)
    [ $# -eq 3 ] || { echo 'Usage: name "New voice 1" "Full Name"'; exit 1; }
    mkdir -p "$(dirname "$VOICES")"
    python "$SCRIPTS/rename_voice.py" "$VOICES" "$2" "$3"
    ;;

  status)
    dir=$(session) || exit 1
    lines=$(wc -l < "$dir/lines.txt")
    last=$(tail -n 1 "$dir/lines.txt" | cut -c1-8)
    capture=$([ -f "$dir/DONE" ] && echo stopped || echo recording)
    transcriber=$(transcriber_running "$dir" && echo running || echo stopped)
    echo "Folder $dir: capture $capture, transcriber $transcriber, $lines lines, last line at ${last:-none}"
    ;;

  stop)
    dir=$(session) || exit 1
    [ -f "$dir/DONE" ] || touch "$dir/STOP"
    for _ in $(seq 1 30); do [ -f "$dir/DONE" ] && break; sleep 1; done
    for _ in $(seq 1 120); do transcriber_running "$dir" || break; sleep 1; done
    rm -f "$dir/STOP"
    if transcriber_running "$dir"; then
      echo "STOP_INCOMPLETE: the transcriber is still working. Run stop again in a minute."
      exit 1
    fi
    cp "$dir/lines.txt" "$dir/transcript.txt"
    rm -f "$dir"/*.wav "$dir"/*-call.txt "$dir"/*-call.srt
    rm -f "$CURRENT"
    echo "STOPPED: $(wc -l < "$dir/transcript.txt") lines in $dir/transcript.txt (audio deleted)"
    ;;

  *)
    sed -n '2,12p' "$0"
    exit 1
    ;;
esac
