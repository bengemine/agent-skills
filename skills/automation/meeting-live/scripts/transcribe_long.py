"""Transcribe Malayalam (Koyal) or English recordings of any length.

The model compares every moment of a clip with every other moment, so memory
grows with the square of the length. A long recording is therefore cut into
short parts at the quietest moment near each cut point, so no word is split.
"""
import argparse
import bisect
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

RATE = 16000
FRAME = 320  # 20 ms at 16 kHz
PER_SECOND = RATE // FRAME

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('audio', nargs='*', help='Audio or video files in any format ffmpeg can read')
parser.add_argument('--out-dir', help='Folder for the results (default: next to each input)')
parser.add_argument('--max-part', type=float, default=20.0, help='Longest part in seconds')
parser.add_argument('--min-part', type=float, default=10.0, help='Shortest part before a cut is allowed')
parser.add_argument('--batch-size', type=int, default=4)
parser.add_argument('--threads', type=int, default=int(os.environ.get('OMP_NUM_THREADS', 6)))
parser.add_argument('--decoder', choices=['rnnt', 'ctc'], default='rnnt')
parser.add_argument('--language', choices=['ml', 'en'], default='ml',
                    help='ml: Koyal, Malayalam and Manglish. en: Fluid Speech Mini, the English model '
                    'agent-video-vision already uses.')
parser.add_argument('--watch', help='Folder that live_capture.py records into: transcribe each part as soon as '
                    'the next one starts, print its lines with clock times, and keep going until stopped.')
parser.add_argument('--voices', help='Voice profiles file (.npz): name each line by its voice. '
                    'Unknown voices are saved as "New voice N"; rename them with rename_voice.py.')
parser.add_argument('--speakers', help='Speaker log from teams_speakers.py: cut at speaker changes and name '
                    'each line. The recording file name must start with its start time, YYYYMMDD-HHMMSS.')
args = parser.parse_args()
if not 0 < args.min_part < args.max_part:
  sys.exit('--min-part must be above 0 and below --max-part')


def log(message):
  print(message, file=sys.stderr, flush=True)


def load_audio(path):
  """Decode any format to 16 kHz mono float samples, straight from ffmpeg."""
  result = subprocess.run(
    ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-vn', '-ac', '1', '-ar', str(RATE),
     '-f', 's16le', '-'], capture_output=True)
  if result.returncode != 0:
    raise RuntimeError(result.stderr.decode(errors='replace').strip() or 'ffmpeg could not read the file')
  return np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def frame_loudness(samples):
  """Loudness per 20 ms frame in dB, smoothed over 200 ms so a cut lands inside a real pause."""
  count = len(samples) // FRAME
  frames = samples[:count * FRAME].reshape(count, FRAME)
  db = 10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-10)
  return np.convolve(db, np.ones(10) / 10, mode='same')


def split_range(loud, begin, end):
  """Sample positions of parts inside [begin, end): cut at the quietest frame between min-part and max-part."""
  per_second = RATE // FRAME
  low, high = int(args.min_part * per_second), int(args.max_part * per_second)
  parts, start, last = [], begin // FRAME, end // FRAME
  while last - start > high:
    cut = start + low + int(np.argmin(loud[start + low:start + high]))
    parts.append((start * FRAME, cut * FRAME))
    start = cut
  parts.append((start * FRAME, end))
  return parts


def split_points(samples):
  loud = frame_loudness(samples)
  return split_range(loud, 0, len(samples)), loud


def speaker_turns(log_path, recording_start, duration):
  """Speaker turns inside this recording as (start s, end s, names), from teams_speakers.py's log.

  Teams lights the ring about half a second after a person starts and keeps it a moment after
  they stop, so each change is moved 0.5 s earlier. Time with no ring is a turn with no name.
  When two rings show at once, the earlier ring is usually still fading, so the turn goes to
  the person whose ring just appeared.
  """
  events, before = [], set()
  for line in open(log_path, encoding='utf-8'):
    when, names = line.rstrip('\n').split('\t')
    now = set(names.split(',')) - {'', 'MEETING-ENDED'}
    arrived = now - before
    label = sorted(arrived)[0] if len(now) > 1 and len(arrived) == 1 else ','.join(sorted(now))
    events.append((float(when) - recording_start - 0.5, label))
    before = now
  turns = []
  for i, (begin, names) in enumerate(events):
    end = events[i + 1][0] if i + 1 < len(events) else duration
    begin, end = max(begin, 0), min(end, duration)
    if end > begin:
      turns.append([begin, end, names])
  if not turns or turns[0][0] > 0:
    turns.insert(0, [0, turns[0][0] if turns else duration, ''])
  merged = []
  for turn in turns:
    # A blip under 0.6 s is ring flicker, not a turn: give it to the previous turn.
    if merged and (turn[2] == merged[-1][2] or turn[1] - turn[0] < 0.6):
      merged[-1][1] = turn[1]
    else:
      merged.append(turn)
  return merged


def is_silent(loud, begin, end):
  """A part with no frame louder than -45 dB has no speech; the model would only invent text."""
  segment = loud[begin // FRAME:max(begin // FRAME + 1, end // FRAME)]
  return segment.size == 0 or segment.max() < -45


def stamp(seconds, comma=False):
  hours, rest = divmod(int(seconds), 3600)
  minutes, secs = divmod(rest, 60)
  millis = int(round((seconds - int(seconds)) * 1000)) % 1000
  text = f'{hours:02d}:{minutes:02d}:{secs:02d}'
  return text + (f',{millis:03d}' if comma else '')


log('Loading the model...')
started = time.perf_counter()
import torch
import nemo.collections.asr as nemo_asr
from nemo.utils import logging as nemo_logging
nemo_logging.setLevel(nemo_logging.ERROR)
torch.set_num_threads(args.threads)
torch.set_num_interop_threads(1)
scripts = Path(__file__).resolve().parent
english = None
if args.language == 'en':
  english = subprocess.Popen(
    [os.environ['FLUID_PYTHON'], str(scripts / 'english_worker.py'), os.environ['FLUID_MODEL']],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
else:
  model = nemo_asr.models.ASRModel.restore_from(str(Path(os.environ['KOYAL_ROOT']) / 'models/koyal-ml-120m-1.0.nemo'), map_location='cpu')
  model.eval()
  if args.decoder == 'ctc':
    model.change_decoding_strategy(decoder_type='ctc')
log(f'Model ready in {time.perf_counter() - started:.1f} s')

def ring_events(log_path, recording_start):
  events = []
  for line in open(log_path, encoding='utf-8'):
    when, names = line.rstrip('\n').split('\t')
    events.append((float(when) - recording_start - 0.5, frozenset(names.split(',')) - {'', 'MEETING-ENDED'}))
  return events


def only_ring(events, start, end):
  """The one person whose ring is lit alone for 80% of [start, end], else None.

  People in the same room light each other's rings, so only a lone ring is trusted as a voice sample.
  """
  share = {}
  for i, (begin, names) in enumerate(events):
    finish = events[i + 1][0] if i + 1 < len(events) else end
    overlap = min(end, finish) - max(start, begin)
    if overlap > 0 and len(names) == 1:
      person = next(iter(names))
      share[person] = share.get(person, 0) + overlap
  best = max(share, key=share.get, default=None)
  return best if best and share[best] >= 0.8 * (end - start) else None


def voice_names(samples, phrases, profiles_path, events=None):
  """Name phrases by voice, using saved voice profiles; no screen needed.

  A voice that matches no profile is grouped with similar unmatched voices and saved as
  "New voice N", to rename once the person is known (rename_voice.py). If a speaker-ring log is
  given, phrases where one ring is lit alone are added to that person's profile, so profiles grow.
  """
  from sklearn.cluster import AgglomerativeClustering
  global voice_model
  if voice_model is None:
    voice_model = nemo_asr.models.EncDecSpeakerLabelModel.from_pretrained(
      'nvidia/speakerverification_en_titanet_large', map_location='cpu')
    voice_model.eval()
  usable = [i for i, (start, end, _) in enumerate(phrases) if end - start >= 0.8]
  embeddings = {}
  with torch.inference_mode():
    for i in usable:
      clip = torch.tensor(samples[int(phrases[i][0] * RATE):int(phrases[i][1] * RATE)])[None]
      _, emb = voice_model.forward(input_signal=clip, input_signal_length=torch.tensor([clip.shape[1]]))
      embeddings[i] = torch.nn.functional.normalize(emb, dim=-1)[0].numpy()
  vectors, owners = [], []
  if os.path.exists(profiles_path):
    saved = np.load(profiles_path)
    vectors, owners = list(saved['vectors']), [str(n) for n in saved['names']]
  for i in usable if events else []:
    person = only_ring(events, phrases[i][0], phrases[i][1])
    if person:
      vectors.append(embeddings[i])
      owners.append(person)

  def centres():
    found = {}
    for person in set(owners):
      rows = [v for v, n in zip(vectors, owners) if n == person]
      if len(rows) >= 3:
        centre = np.mean(rows, axis=0)
        found[person] = centre / np.linalg.norm(centre)
    return found

  def closest(emb, voices):
    scores = sorted(((float(emb @ v), p) for p, v in voices.items()), reverse=True)
    # Trust the closest voice only when it is close and clearly closer than the next one.
    if scores and scores[0][0] >= 0.45 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.05):
      return scores[0][1]
    return None

  voices = centres()
  names = {i: closest(e, voices) for i, e in embeddings.items()}
  # Very confident matches join the profile, so it keeps learning new mics and rooms
  # without drifting towards someone else.
  for i, person in names.items():
    if person and float(embeddings[i] @ voices[person]) >= 0.65 and owners.count(person) < 300:
      vectors.append(embeddings[i])
      owners.append(person)
  unknown = [i for i, n in names.items() if n is None and phrases[i][1] - phrases[i][0] >= 1.5]
  if len(unknown) >= 3:
    groups = AgglomerativeClustering(n_clusters=None, distance_threshold=0.6, metric='cosine',
                                     linkage='average').fit_predict(np.array([embeddings[i] for i in unknown]))
    taken = {int(n.split()[-1]) for n in owners if n.startswith('New voice ')}
    for group in set(groups):
      members = [i for i, g in zip(unknown, groups) if g == group]
      if len(members) >= 3:
        label = f'New voice {max(taken, default=0) + 1}'
        taken.add(max(taken, default=0) + 1)
        for i in members:
          vectors.append(embeddings[i])
          owners.append(label)
          names[i] = label
  if vectors:
    np.savez(profiles_path, vectors=np.array(vectors), names=np.array(owners))
  return {i: n for i, n in names.items() if n}


voice_model = None


def main_speaker(turns, turn_starts, start, end):
  """The person whose ring covers most of [start, end]; no name if rings cover under a third of it."""
  share = {}
  for i in range(max(0, bisect.bisect_right(turn_starts, start) - 1), len(turns)):
    begin, finish, names = turns[i]
    if begin >= end:
      break
    overlap = min(end, finish) - max(start, begin)
    people = [n for n in names.split(',') if n]
    for person in people:
      share[person] = share.get(person, 0) + max(0, overlap) / len(people)
  if not share or max(share.values()) < (end - start) / 3:
    return ''
  return max(share, key=share.get)


def english_words(samples, ranges):
  """English through the Fluid Speech Mini worker. It gives each word's start; a word ends where
  the next one starts, or 0.6 s later."""
  import soundfile
  import tempfile
  found = []
  for b, e in ranges:
    with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as clip:
      soundfile.write(clip.name, samples[b:e], RATE)
    english.stdin.write(clip.name + '\n')
    english.stdin.flush()
    reply = json.loads(english.stdout.readline())
    os.unlink(clip.name)
    if isinstance(reply, dict):
      raise RuntimeError(f"English model: {reply['error']}")
    starts = [b / RATE + s for _, s in reply]
    for i, (word, _) in enumerate(reply):
      end = min(starts[i + 1], starts[i] + 0.6) if i + 1 < len(reply) else min(starts[i] + 0.6, e / RATE)
      found.append((starts[i], max(end, starts[i] + 0.05), word))
  return found


def transcribe_words(samples, ranges, label):
  """Transcribe sample ranges; return (start s, end s, word) with times measured from the recording start."""
  if english:
    return english_words(samples, ranges)
  found = []
  with torch.inference_mode():
    step = max(args.batch_size, 10)
    for i in range(0, len(ranges), step):
      group = ranges[i:i + step]
      output = model.transcribe([samples[b:e] for b, e in group], batch_size=args.batch_size,
                                timestamps=True, verbose=False)
      if isinstance(output, tuple):
        output = output[0]
      for (b, _), hyp in zip(group, output):
        found += [(b / RATE + w['start'], b / RATE + w['end'], w['word'])
                  for w in (hyp.timestamp or {}).get('word', [])]
      log(f'  {min(i + step, len(ranges))}/{len(ranges)} {label} done')
  return found


def word_mask(frames, words, margin):
  mask = np.zeros(frames, bool)
  pad = int(margin * PER_SECOND)
  for start, end, _ in words:
    mask[max(0, int(start * PER_SECOND) - pad):int(end * PER_SECOND) + pad] = True
  return mask


def uncovered_speech(loud, words):
  """Loud stretches of 1 s or more with no word near them.

  Inside a long part the model sometimes skips whole sentences, mostly short replies from a
  second speaker. Transcribed again on their own, those stretches come back.
  """
  covered = word_mask(len(loud), words, margin=0.3)
  speech = loud > -35
  gaps, i = [], 0
  while i < len(loud):
    if speech[i] and not covered[i]:
      j = i
      while j < len(loud) and not covered[j] and speech[j:j + PER_SECOND // 2].any():
        j += 1
      if j - i >= PER_SECOND:
        pad = int(0.3 * PER_SECOND)
        gaps.append((max(0, i - pad) * FRAME, min(len(loud), j + pad) * FRAME))
      i = j
    else:
      i += 1
  return gaps


def to_wsl_path(name):
  if len(name) > 2 and name[1] == ':' and name[2] in '\\/':
    return subprocess.run(['wslpath', '-u', name], capture_output=True, text=True, check=True).stdout.strip()
  return name


def process(name):
  global failures
  source = Path(to_wsl_path(name)).resolve()
  try:
    started = time.perf_counter()
    samples = load_audio(source)
    if samples.size < RATE // 10:
      raise RuntimeError('the file has no audio or is shorter than 0.1 seconds')
    duration = samples.size / RATE
    loud = frame_loudness(samples)
    # Parts are not cut at speaker changes: short clips lose context and the model guesses badly.
    # Each word gets its speaker from its own time instead.
    turns = []
    if args.speakers:
      recording_start = time.mktime(time.strptime(source.name[:15], '%Y%m%d-%H%M%S'))
      turns = speaker_turns(args.speakers, recording_start, duration)
    turn_starts = [t[0] for t in turns]
    speech = [(b, e) for b, e in split_range(loud, 0, len(samples)) if not is_silent(loud, b, e)]
    log(f'{source.name}: {stamp(duration)} long, {len(speech)} parts to transcribe')

    words = transcribe_words(samples, speech, 'parts')
    gaps = uncovered_speech(loud, words)
    if gaps:
      spoken = word_mask(len(loud), words, margin=0)
      for word in transcribe_words(samples, gaps, 'skipped stretches'):
        if not spoken[min(len(loud) - 1, int((word[0] + word[1]) / 2 * PER_SECOND))]:
          words.append(word)

    out_dir = Path(args.out_dir).resolve() if args.out_dir else source.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    # Rings flicker when people trade quick replies, so a name is decided per phrase, not per word.
    phrases = []
    for start, end, word in sorted(words):
      if phrases and start - phrases[-1][1] < 0.5 and phrases[-1][2][-1:] not in ('.', '?', '!'):
        phrases[-1][1], phrases[-1][2] = end, f'{phrases[-1][2]} {word}'
      else:
        phrases.append([start, end, word])
    by_voice = {}
    if args.voices:
      by_voice = voice_names(samples, phrases, args.voices,
                             ring_events(args.speakers, recording_start) if args.speakers else None)
    lines = []
    for i, (start, end, text) in enumerate(phrases):
      who = by_voice.get(i) or main_speaker(turns, turn_starts, start, end)
      if lines and lines[-1][3] == who and start - lines[-1][1] < 1.5 and end - lines[-1][0] < 25:
        lines[-1][1], lines[-1][2] = end, f'{lines[-1][2]} {text}'
      else:
        lines.append([start, end, text, who])
    lines = [(int(b * RATE), int(e * RATE), f'{n}: {t}' if n else t) for b, e, t, n in lines]
    (out_dir / f'{source.stem}.txt').write_text('\n'.join(t for _, _, t in lines) + '\n', encoding='utf-8')
    srt = [f'{n}\n{stamp(b / RATE, True)} --> {stamp(e / RATE, True)}\n{t}\n'
           for n, (b, e, t) in enumerate(lines, 1)]
    (out_dir / f'{source.stem}.srt').write_text('\n'.join(srt), encoding='utf-8')
    elapsed = time.perf_counter() - started
    log(f'  Done in {elapsed:.1f} s ({duration / elapsed:.1f}x faster than playback)')
    log(f'  Saved {out_dir / (source.stem + ".txt")} and .srt')
    if args.watch:
      began = time.mktime(time.strptime(source.name[:15], '%Y%m%d-%H%M%S'))
      for b, _, t in lines:
        print(time.strftime('%H:%M:%S', time.localtime(began + b / RATE)), t, flush=True)
  except Exception as error:
    failures += 1
    log(f'{source.name}: FAILED - {error}')


failures = 0
for name in args.audio:
  process(name)
# Follow a live recording: a part is finished once the next part has started, or once
# live_capture.py has written DONE; then the last part is transcribed too and this stops.
while args.watch:
  finished = (Path(args.watch) / 'DONE').exists()
  parts = sorted(Path(args.watch).glob('*-call.wav'))
  for part in parts if finished else parts[:-1]:
    if not part.with_suffix('.txt').exists():
      process(str(part))
  if finished:
    break
  time.sleep(2)
sys.exit(1 if failures else 0)
