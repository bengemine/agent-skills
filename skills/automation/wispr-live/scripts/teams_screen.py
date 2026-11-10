#!/usr/bin/env python3
"""Keep pictures of what is shown in a Teams meeting, for reading the shared screen.

One PowerShell runs for the whole meeting and sends a picture of the Teams meeting
window every half second. The last 30 seconds stay in memory. A picture is saved when:
  screen    the shared screen changed and then settled (scrolling ends on the final view)
  moving    the screen keeps changing; one picture every few seconds while it moves
  said      every transcript line: the picture from the moment its words started, taken from
            memory, so the cursor shows what was meant. A line on an unchanged screen (cursor
            included) reuses the picture before it. No word list: the wrap-up reads the words
Each meeting gets its own folder %TEMP%\\wispr-shots\\<meeting-id>, with timeline.tsv
listing every picture, why it was saved, and for `said` rows the words spoken.
Teams must not be minimized (behind other windows is fine).

  teams_screen.py shot                    one picture now; prints its path
  teams_screen.py watch                   run until stopped
  teams_screen.py latest [--n N]          paths of the newest N pictures
  teams_screen.py list                    every picture of the meeting, oldest first
  teams_screen.py digest                  group the pictures into screens; contact sheets, cursor crops, said.tsv
  teams_screen.py clear                   delete the meeting's pictures and folder
All take --meeting <id>; the default is the live meeting, else the latest one.
"""
import argparse, base64, collections, glob, io, os, re, shutil, subprocess, sys, time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PS = os.path.join(HERE, 'teams_screen.ps1')
sys.path.insert(0, HERE)
import wispr_live  # noqa: E402  (same folder; picks the meeting and reads its transcript)

BUFFER_MS = 30000      # pictures kept in memory
CHANGED = 0.008        # share of pixels that differ: the screen really changed
STILL = 0.002          # below this between two pictures in a row, the screen is still
MOVING_EVERY_MS = 4000 # while it keeps moving, save this often
SHARE_LAG_MS = 700     # Teams shows a shared screen about this late
CURSOR_PX = 12         # at quarter size, this many changed pixels = the cursor or something small moved


def base_dir():
    win = subprocess.run(['cmd.exe', '/c', 'echo %TEMP%'], capture_output=True, text=True, cwd='/mnt/c').stdout.strip()
    return os.path.join(subprocess.run(['wslpath', '-u', win], capture_output=True, text=True).stdout.strip(), 'wispr-shots')


def winp(p):
    return subprocess.run(['wslpath', '-w', p], capture_output=True, text=True).stdout.strip()


def start_stream(every_ms, once=False):
    """powershell -File needs a Windows path, so the script is copied into the Windows folder."""
    ps = os.path.join(base_dir(), 'teams_screen.ps1')
    os.makedirs(os.path.dirname(ps), exist_ok=True)
    shutil.copyfile(PS, ps)
    cmd = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', winp(ps), '-EveryMs', str(every_ms)]
    return subprocess.Popen(cmd + (['-Once'] if once else []), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            cwd='/mnt/c', text=True, bufsize=1)


def thumb(jpeg):
    """64x36 grey picture of the shared area. The top bar (call timer) and the people column on
    the right change all the time, so they are cut off. JPEG draft mode decodes at 1/8 size, fast."""
    from PIL import Image
    im = Image.open(io.BytesIO(jpeg))
    im.draft('L', (im.size[0] // 8, im.size[1] // 8))
    w, h = im.size
    return im.convert('L').crop((0, int(h * 0.095), int(w * 0.86), h)).resize((64, 36)).tobytes()


def diff(a, b):
    """Share of pixels that clearly differ; small video noise is ignored."""
    if a is None or b is None:
        return 1.0
    return sum(abs(x - y) > 24 for x, y in zip(a, b)) / len(a)


def fine(jpeg):
    """Quarter-size grey picture, detailed enough to see the cursor move."""
    from PIL import Image
    im = Image.open(io.BytesIO(jpeg))
    im.draft('L', (im.size[0] // 4, im.size[1] // 4))
    return im.convert('L').tobytes()


def pictures(d):
    return sorted(glob.glob(os.path.join(d, 's-*.jpg')) + glob.glob(os.path.join(d, 's-*.png')))


class Keeper:
    def __init__(self, folder, d):
        self.folder, self.d = folder, d
        self.buf = collections.deque()          # (epoch_ms, jpeg, thumb)
        self.kept = None                        # thumb of the last saved picture
        self.prev = None
        self.still = 0
        self.move_since = None
        self.said_fine, self.said_name = None, None
        self.seen = {o['id'] for o in wispr_live.load_lines(folder)}
        self.last_poll = 0
        self.ended = False

    def save(self, t, jpeg, th, why, words='', name=None):
        """Writes the picture (unless name points to one already saved) and a timeline row."""
        if name is None:
            name = datetime.fromtimestamp(t / 1000).strftime('s-%Y%m%d-%H%M%S-') + f'{t % 1000:03d}-{why}.jpg'
            with open(os.path.join(self.d, name), 'wb') as f:
                f.write(jpeg)
            self.kept = th
        with open(os.path.join(self.d, 'timeline.tsv'), 'a', encoding='utf-8') as f:
            f.write(f"{datetime.fromtimestamp(t / 1000):%H:%M:%S}\t{name}\t{why}\t{words}\n")
        return name

    def frame(self, t, jpeg):
        th = thumb(jpeg)
        self.buf.append((t, jpeg, th))
        while self.buf and self.buf[0][0] < t - BUFFER_MS:
            self.buf.popleft()
        from_kept, from_prev = diff(th, self.kept), diff(th, self.prev)
        self.prev = th
        if from_kept < CHANGED:                 # same screen as the last saved picture
            self.still, self.move_since = 0, None
            return
        if from_prev < STILL:
            self.still += 1
            if self.still >= 2:                 # still for a second: save the settled view
                self.save(t, jpeg, th, 'screen')
                self.still, self.move_since = 0, None
            return
        self.still = 0
        self.move_since = self.move_since or t
        if t - self.move_since >= MOVING_EVERY_MS:
            self.save(t, jpeg, th, 'moving')
            self.move_since = t

    def poll_speech(self, now):
        """Every transcript line gets the picture from when its words started (lines arrive a few
        seconds late, so it comes from memory). No word list: the wrap-up decides, from the text,
        which lines are about the screen. A line whose picture matches the last one, cursor included,
        points to that file instead of saving a copy."""
        if now - self.last_poll < 1500:
            return
        self.last_poll = now
        self.ended = not wispr_live.is_live(self.folder)
        lines = wispr_live.load_lines(self.folder)
        for o in lines:
            if o['id'] in self.seen:
                continue
            self.seen.add(o['id'])
            if wispr_live.is_echo(o, lines):
                continue
            want = o['startEpochMs'] + SHARE_LAG_MS
            if not self.buf or want < self.buf[0][0]:
                continue
            t, jpeg, th = min(self.buf, key=lambda f: abs(f[0] - want))
            if abs(t - want) > 2000:
                continue
            f = fine(jpeg)
            same = self.said_fine is not None and len(f) == len(self.said_fine) and \
                sum(abs(x - y) > 40 for x, y in zip(f, self.said_fine)) < CURSOR_PX
            self.said_name = self.save(t, jpeg, th, 'said', wispr_live.fmt(o), self.said_name if same else None)
            self.said_fine = f


GROUP_STEP = 0.08      # a jump this big from the picture before starts a new screen
GROUP_DRIFT = 0.25     # so does drifting this far from the group's first picture (slow scrolling)


def grey(path, size):
    """The shared area of a saved picture as a small grey picture (same crop as thumb)."""
    from PIL import Image
    im = Image.open(path)
    w, h = im.size
    return im.convert('L').crop((0, int(h * 0.095), int(w * 0.86), h)).resize(size)


def timeline(d):
    """Rows of timeline.tsv as (time, file, why, words). One file can appear in several rows."""
    rows = []
    try:
        with open(os.path.join(d, 'timeline.tsv'), encoding='utf-8') as f:
            for line in f:
                parts = line.rstrip('\n').split('\t')
                if len(parts) >= 3:
                    rows.append((parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else ''))
    except FileNotFoundError:
        pass
    return rows


def stamp(path):
    m = re.search(r's-(\d{8})-(\d{6})', os.path.basename(path))
    return datetime.strptime(m.group(1) + m.group(2), '%Y%m%d%H%M%S') if m else None


def digest(d):
    """Groups near-identical pictures, picks one per group, makes contact sheets and cursor crops,
    so the wrap-up reads a few images instead of every picture. Writes into <folder>/digest."""
    from PIL import Image, ImageChops, ImageDraw
    pics = [p for p in pictures(d) if '/_working-files/' not in p]
    if not pics:
        return print('NO_PICTURES')
    rows = timeline(d)
    why = {}
    for _, f, w, _ in rows:
        why.setdefault(f, w)
    out = os.path.join(d, '_working-files')   # for the wrap-up only; deleted with the pictures
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    groups, first, prev = [], None, None
    for p in pics:
        g = grey(p, (64, 36)).tobytes()
        if prev is None or diff(g, prev) > GROUP_STEP or diff(g, first) > GROUP_DRIFT:
            groups.append([]); first = g
        groups[-1].append(p); prev = g
    # One picture per group: the last settled one, else the last one.
    reps = []
    for grp in groups:
        settled = [p for p in grp if why.get(os.path.basename(p)) == 'screen']
        reps.append((settled or grp)[-1])
    # Contact sheets: 9 groups per sheet, each tile labelled with its group number and time.
    tw, th = 640, 384
    sheets = []
    for i in range(0, len(reps), 9):
        sheet = Image.new('RGB', (tw * 3, th * 3), 'white')
        for j, p in enumerate(reps[i:i + 9]):
            im = Image.open(p).convert('RGB'); w, h = im.size
            im = im.crop((0, int(h * 0.095), int(w * 0.86), h)); im.thumbnail((tw - 8, th - 28))  # the shared screen only
            x, y = (j % 3) * tw + 4, (j // 3) * th + 24
            sheet.paste(im, (x, y))
            t = stamp(p)
            ImageDraw.Draw(sheet).text((x, y - 20), f"G{i + j + 1}  {t:%H:%M:%S}" if t else f"G{i + j + 1}", fill='black')
        path = os.path.join(out, f'sheet-{i // 9 + 1:02d}.jpg')
        sheet.save(path, quality=80); sheets.append(path)
    # Cursor crops for spoken-line pictures. Timers, clocks and video flicker change in almost every
    # picture, so spots that change often across the meeting are ignored; the crop goes around the
    # largest remaining change. No real change, no crop: then the full picture is the one to read.
    import numpy as np
    def small(p):
        im = Image.open(p).convert('L'); w, h = im.size
        return np.asarray(im.crop((0, int(h * 0.095), int(w * 0.86), h)).resize((w // 4, (h - int(h * 0.095)) // 4)), dtype=np.int16), w, h
    arrs = [small(p) for p in pics]
    moved = [np.abs(arrs[i][0] - arrs[i - 1][0]) > 40 if arrs[i][0].shape == arrs[i - 1][0].shape else None for i in range(len(arrs))]
    shapes = [m.shape for m in moved[1:] if m is not None]
    shape = max(set(shapes), key=shapes.count) if shapes else None
    busy = None
    if shape:
        same = [m for m in moved[1:] if m is not None and m.shape == shape]
        busy = np.mean(same, axis=0) > 0.25        # changes in over a quarter of the pictures
    crops, cell = {}, 12
    for i, p in enumerate(pics):
        m = moved[i] if i else None
        if why.get(os.path.basename(p)) not in ('said', 'pointing') or m is None:
            continue
        if busy is not None and m.shape == busy.shape:
            m = m & ~busy
        gh, gw = m.shape[0] // cell, m.shape[1] // cell
        grid = m[:gh * cell, :gw * cell].reshape(gh, cell, gw, cell).sum(axis=(1, 3))
        if grid.max() < 6:
            continue                               # nothing real moved
        # Up to two largest connected changes: a moved cursor leaves one where it was and one where it is.
        _, w, h = arrs[i]
        top = int(h * 0.095)
        left = grid.copy()
        boxes = []
        for _ in range(2):
            if left.max() < 6:
                break
            start = np.unravel_index(left.argmax(), left.shape)
            seen, todo = {start}, [start]
            while todo:
                y, x = todo.pop()
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < gh and 0 <= nx < gw and (ny, nx) not in seen and left[ny, nx] > 0:
                        seen.add((ny, nx)); todo.append((ny, nx))
            for c in seen:
                left[c] = 0
            ys, xs = [c[0] for c in seen], [c[1] for c in seen]
            boxes.append((min(xs) * cell * 4, min(ys) * cell * 4 + top, (max(xs) + 1) * cell * 4, (max(ys) + 1) * cell * 4 + top))
        if not boxes:
            continue
        union = (min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes))
        if (union[2] - union[0]) * (union[3] - union[1]) <= w * h * 0.25:
            boxes = [union]                        # close together: one crop shows both
        if any((r - l) * (btm - t) > w * h * 0.4 for l, t, r, btm in boxes):
            continue                               # a big change is a new screen: read the whole picture
        paths = []
        for k, (l, t, r, btm) in enumerate(boxes):
            cx, cy = (l + r) // 2, (t + btm) // 2
            bw, bh = max(r - l + 240, 760), max(btm - t + 200, 460)
            c = Image.open(p).crop((max(0, cx - bw // 2), max(0, cy - bh // 2), min(w, cx + bw // 2), min(h, cy + bh // 2)))
            cp = os.path.join(out, f'crop{k + 1}-' + os.path.basename(p))
            c.save(cp, quality=85); paths.append(cp)
        crops[p] = ' ; '.join(paths)
    # said.tsv: every spoken line with its picture, crop and screen group, for the wrap-up to read as text.
    group_of = {p: n for n, grp in enumerate(groups, 1) for p in grp}
    full = {os.path.basename(p): p for p in pics}
    said = [r for r in rows if r[2] in ('said', 'pointing')]
    with open(os.path.join(out, 'said.tsv'), 'w', encoding='utf-8') as f:
        f.write('time\tgroup\tpicture\tcrop\twords\n')
        for t, name, _, words in said:
            p = full.get(name, '')
            f.write(f"{t}\tG{group_of.get(p, '?')}\t{p}\t{crops.get(p, '')}\t{words}\n")
    print(f"{len(pics)} pictures -> {len(groups)} screen groups. {len(said)} spoken lines with pictures, "
          f"{len(crops)} cursor crops: {os.path.join(out, 'said.tsv')}")
    print("Sheets: " + ' '.join(sheets))
    for n, (grp, rep) in enumerate(zip(groups, reps), 1):
        a, b = stamp(grp[0]), stamp(grp[-1])
        print(f"G{n}  {a:%H:%M:%S}-{b:%H:%M:%S}  {len(grp)} pics  best {rep}")

def watch(args):
    folder = wispr_live.pick_meeting(args.meeting)
    d = os.path.join(base_dir(), os.path.basename(folder))
    os.makedirs(d, exist_ok=True)
    k = Keeper(folder, d)
    p = start_stream(args.every_ms)
    print(datetime.now().strftime('%H:%M:%S'), 'WATCHING', os.path.basename(folder), flush=True)
    for line in p.stdout:
        if line.startswith('S '):
            print(datetime.now().strftime('%H:%M:%S'), line[2:].strip(), flush=True)
        elif line.startswith('F '):
            _, t, b64 = line.split(' ', 2)
            try:
                k.frame(int(t), base64.b64decode(b64))
            except (OSError, ValueError):
                continue                        # a broken picture; the next one comes in half a second
        k.poll_speech(int(time.time() * 1000))
        if k.ended:
            print(datetime.now().strftime('%H:%M:%S'), 'MEETING_ENDED', flush=True)
            break
    p.kill()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--meeting', help='meeting folder id (default: the live one, else the latest)')
    m = argparse.ArgumentParser(add_help=False)  # --meeting also works after the command
    m.add_argument('--meeting', default=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('shot', parents=[m])
    w = sub.add_parser('watch', parents=[m]); w.add_argument('--every-ms', type=int, default=500)
    l = sub.add_parser('latest', parents=[m]); l.add_argument('--n', type=int, default=1)
    for name in ('list', 'clear', 'digest'):
        sub.add_parser(name, parents=[m])
    a = ap.parse_args()
    if a.cmd == 'watch':
        return watch(a)
    d = os.path.join(base_dir(), os.path.basename(wispr_live.pick_meeting(a.meeting)))
    if a.cmd == 'shot':
        os.makedirs(d, exist_ok=True)
        p = start_stream(500, once=True)
        for line in p.stdout:
            if line.startswith('F '):
                _, t, b64 = line.split(' ', 2)
                path = os.path.join(d, datetime.fromtimestamp(int(t) / 1000).strftime('s-%Y%m%d-%H%M%S-shot.jpg'))
                with open(path, 'wb') as f:
                    f.write(base64.b64decode(b64))
                print(path)
            elif line.startswith('S ') and 'CAPTURING' not in line:
                print(line[2:].strip())
        p.wait()
    elif a.cmd == 'latest':
        print('\n'.join(pictures(d)[::-1][:a.n]) or 'NO_PICTURES')
    elif a.cmd == 'digest':
        digest(d)
    elif a.cmd == 'list':
        print('\n'.join(pictures(d)) or 'NO_PICTURES')
    elif a.cmd == 'clear':
        shutil.rmtree(d, ignore_errors=True)
        print('cleared', d)


if __name__ == '__main__':
    main()
