#!/usr/bin/env python3
"""Read a Wispr Flow meeting transcript while the meeting is still running.

Read-only: it never writes to the Wispr Flow folder. Its only state is a list of
lines already shown, in ~/.cache/wispr-live/<meeting-id>.seen.json.

  wispr_live.py find                       which meeting is live (or the latest)
  wispr_live.py read [--last N | --new]    print transcript lines
  wispr_live.py watch [--every SEC]        print new lines as they arrive
"""
import argparse, difflib, glob, json, os, signal, sys, time
from datetime import datetime

ENDED_FILES = ('refined.ndjson', 'native-language-evidence.json', 'upload.ogg')
STATE_DIR = os.path.expanduser('~/.cache/wispr-live')


def meetings_dir():
    d = os.environ.get('WISPR_MEETINGS_DIR')
    if d:
        return d
    found = glob.glob('/mnt/c/Users/*/AppData/Roaming/Wispr Flow/meetings')
    if not found:
        sys.exit('No Wispr Flow meetings folder found. Set WISPR_MEETINGS_DIR.')
    return max(found, key=os.path.getmtime)


def is_live(folder):
    """Wispr Flow writes the ENDED_FILES when a recording stops; a folder untouched for 15 minutes is a dead recording.
    Audio still growing wins: leaving and rejoining a call writes the ENDED_FILES but keeps recording into the same folder."""
    pcm = []
    for p in glob.glob(os.path.join(folder, '*.pcm')):
        try:
            pcm.append(os.path.getmtime(p))
        except FileNotFoundError:  # Wispr Flow renames or removes audio files mid-call
            pass
    if pcm and time.time() - max(pcm) < 30:
        return True
    if any(os.path.exists(os.path.join(folder, f)) for f in ENDED_FILES):
        return False
    newest = max((e.stat().st_mtime for e in os.scandir(folder)), default=0)
    return time.time() - newest < 900


def pick_meeting(meeting_id):
    base = meetings_dir()
    if meeting_id:
        return os.path.join(base, meeting_id)
    folders = [e.path for e in os.scandir(base)
               if e.is_dir() and not e.name.startswith('.') and os.path.exists(os.path.join(e.path, 'audio-devices.json'))]
    if not folders:
        sys.exit(f'No meetings in {base}.')
    folders.sort(key=os.path.getmtime, reverse=True)
    live = [f for f in folders if is_live(f)]
    return (live or folders)[0]


def local(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000).astimezone()


def load_lines(folder):
    """Speech lines in recording order. Marker lines (e.g. dictation) have no startRecordingMs and are skipped."""
    rows = {}
    try:
        with open(os.path.join(folder, 'live.ndjson'), encoding='utf-8') as f:
            for raw in f:
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                if 'startRecordingMs' in o and o.get('text', '').strip():
                    rows[o['id']] = o
    except FileNotFoundError:
        pass
    return sorted(rows.values(), key=lambda o: o['startRecordingMs'])


def is_echo(line, lines):
    """The mic often picks up the other side from the speakers; drop a mic line that repeats a nearby speaker line."""
    if line['speaker']['source'] != 'mic':
        return False
    for o in lines:
        if o['speaker']['source'] == 'system' and abs(o['startRecordingMs'] - line['startRecordingMs']) < 10000:
            if difflib.SequenceMatcher(None, o['text'], line['text']).ratio() > 0.6:
                return True
    return False


def fmt(o):
    sp = o['speaker']
    # Wispr fills name from Teams' speaking indicator when it can; else fall back to its voice number.
    who = 'Me' if sp['source'] == 'mic' else sp.get('name') or f"Them{max(sp['id'] - 1000, 1)}"
    clock = local(o['startEpochMs']).strftime('%I:%M:%S %p %Z').lstrip('0')
    return f"[{clock} · {o['timestamp']}] {who}: {o['text'].strip()}"


def state_path(folder):
    return os.path.join(STATE_DIR, os.path.basename(folder) + '.seen.json')


def load_seen(folder):
    try:
        with open(state_path(folder)) as f:
            return set(json.load(f))
    except (FileNotFoundError, ValueError):
        return set()


def save_seen(folder, seen):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(state_path(folder), 'w') as f:
        json.dump(sorted(seen), f)


def cmd_find(args):
    folder = pick_meeting(args.meeting)
    meta = {}
    try:
        with open(os.path.join(folder, 'speakers.observations.ndjson'), encoding='utf-8') as f:
            meta = json.loads(f.readline()).get('meta', {})
    except (FileNotFoundError, ValueError):
        pass
    started = meta.get('startedAtEpochMs')
    print(json.dumps({
        'meeting': os.path.basename(folder),
        'live': is_live(folder),
        'platform': meta.get('platform'),
        'started': local(started).strftime('%Y-%m-%d %I:%M %p %Z') if started else None,
        'lines_so_far': len(load_lines(folder)),
        'folder': folder,
    }, indent=1))


def cmd_read(args):
    folder = pick_meeting(args.meeting)
    lines = load_lines(folder)
    seen = load_seen(folder)
    shown = [o for o in lines if o['id'] not in seen] if args.new else lines[-args.last:] if args.last else lines
    for o in shown:
        if not is_echo(o, lines):
            print(fmt(o))
    if args.new:
        save_seen(folder, seen | {o['id'] for o in shown})
    if not is_live(folder):
        print('# meeting has ended')


def cmd_watch(args):
    folder = pick_meeting(args.meeting)
    seen = load_seen(folder) if args.catch_up else {o['id'] for o in load_lines(folder)}
    save_seen(folder, seen)
    print(f"WATCHING {os.path.basename(folder)} every {args.every}s", flush=True)
    while True:
        time.sleep(args.every)
        lines = load_lines(folder)
        new = [o for o in lines if o['id'] not in seen]
        if new:
            seen |= {o['id'] for o in new}
            save_seen(folder, seen)
            out = [fmt(o) for o in new if not is_echo(o, lines)]
            if out and args.to:
                # Lines go to a file; only an ASCII notice reaches the terminal, which garbles non-Latin text.
                n = len(glob.glob(os.path.join(args.to, 'b-*.txt'))) + 1
                path = os.path.join(args.to, f'b-{n}.txt')
                with open(path, 'w', encoding='utf-8') as f:
                    f.write('\n'.join(out) + '\n')
                print(f"{datetime.now():%H:%M} batch {n}: {len(out)} lines -> {path}", flush=True)
            elif out:
                print('\n'.join(out), flush=True)
        if not is_live(folder):
            print('MEETING_ENDED', flush=True)
            return


def main():
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('find', 'read', 'watch'):
        s = sub.add_parser(name)
        s.add_argument('--meeting', help='meeting folder id (default: the live one, else the latest)')
        if name == 'read':
            g = s.add_mutually_exclusive_group()
            g.add_argument('--last', type=int, help='only the last N lines')
            g.add_argument('--new', action='store_true', help='only lines not shown before, then mark them shown')
        if name == 'watch':
            s.add_argument('--every', type=float, default=5, help='seconds between checks (default 5, minimum 2)')
            s.add_argument('--catch-up', action='store_true', help='first print lines not shown before, instead of starting from now')
            s.add_argument('--to', help='write each batch to DIR/b-N.txt and print only a one-line notice')
    args = p.parse_args()
    if args.cmd == 'watch':
        args.every = max(args.every, 2)
        if args.to:
            os.makedirs(args.to, exist_ok=True)
    {'find': cmd_find, 'read': cmd_read, 'watch': cmd_watch}[args.cmd](args)


if __name__ == '__main__':
    main()
