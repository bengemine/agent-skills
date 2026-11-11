"""Log who is speaking in a Teams meeting, from the purple ring Teams draws around the speaker's tile.

Run with Windows Python. Usage: python teams_speakers.py <log file>
Writes one line per change: "<epoch seconds>\t<comma-separated names speaking now>".
Works while the meeting window is covered by other windows. Stops when the meeting window closes.
"""
import ctypes
import ctypes.wintypes as w
import os
import sys
import threading
import time

import numpy as np
import uiautomation as auto
from PIL import Image

RING = np.array([127, 133, 245])
u, g = ctypes.windll.user32, ctypes.windll.gdi32
ctypes.windll.shcore.SetProcessDpiAwareness(2)
# Handles are 64-bit; without these declarations ctypes truncates them to 32-bit ints.
u.GetDC.restype = w.HDC
u.GetDC.argtypes = [w.HWND]
u.ReleaseDC.argtypes = [w.HWND, w.HDC]
u.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
g.CreateCompatibleDC.restype = w.HDC
g.CreateCompatibleDC.argtypes = [w.HDC]
g.CreateCompatibleBitmap.restype = w.HBITMAP
g.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
g.DeleteObject.argtypes = [w.HGDIOBJ]
g.DeleteDC.argtypes = [w.HDC]
tiles = {}


class BMI(ctypes.Structure):
  _fields_ = [('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_int32), ('biHeight', ctypes.c_int32),
              ('biPlanes', ctypes.c_uint16), ('biBitCount', ctypes.c_uint16), ('biCompression', ctypes.c_uint32),
              ('biSizeImage', ctypes.c_uint32), ('a', ctypes.c_int32), ('b', ctypes.c_int32),
              ('c', ctypes.c_uint32), ('d', ctypes.c_uint32)]


def meeting_window():
  found = []

  def cb(h, _):
    n = u.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, b, n + 1)
    if b.value.startswith('Meeting in ') and 'Microsoft Teams' in b.value:
      found.append(h)
    return True
  u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)(cb), 0)
  return found[0] if found else None


def capture(h):
  r = w.RECT()
  u.GetClientRect(h, ctypes.byref(r))
  width, height = r.right, r.bottom
  dc = u.GetDC(h)
  mdc = g.CreateCompatibleDC(dc)
  bmp = g.CreateCompatibleBitmap(dc, width, height)
  g.SelectObject(mdc, bmp)
  u.PrintWindow(h, mdc, 3)  # 3 = client area + full content, needed for GPU-drawn windows
  buf = ctypes.create_string_buffer(width * height * 4)
  g.GetDIBits(mdc, bmp, 0, height, buf, ctypes.byref(BMI(ctypes.sizeof(BMI), width, -height, 1, 32)), 0)
  g.DeleteObject(bmp)
  g.DeleteDC(mdc)
  u.ReleaseDC(h, dc)
  origin = w.POINT(0, 0)
  u.ClientToScreen(h, ctypes.byref(origin))
  return np.frombuffer(buf, np.uint8).reshape(height, width, 4)[:, :, 2::-1], origin.x, origin.y


def refresh_tiles():
  """Tile names and positions come from the accessibility tree; it is slow, so refresh in the background."""
  auto.InitializeUIAutomationInCurrentThread()
  while True:
    try:
      win = auto.WindowControl(searchDepth=1, RegexName='^Meeting in .*Microsoft Teams')
      found = {}
      for c, _ in auto.WalkControl(win, maxDepth=40):
        name = c.Name or ''
        if c.ControlTypeName == 'MenuItemControl' and name.endswith('Context menu is available'):
          person = name.split(',')[0]
        elif c.ControlTypeName == 'ImageControl' and name.startswith('Myself video,'):
          person = name.split(',')[1].strip()
        else:
          continue
        r = c.BoundingRectangle
        found[person] = (r.left, r.top, r.right, r.bottom)
      if found:
        tiles.clear()
        tiles.update(found)
    except Exception as error:
      print('tile refresh failed:', error, file=sys.stderr, flush=True)
    time.sleep(15)


threading.Thread(target=refresh_tiles, daemon=True).start()
log = open(sys.argv[1], 'a', encoding='utf-8')
screens = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'screens')
os.makedirs(screens, exist_ok=True)
last, last_screen = None, 0
while True:
  h = meeting_window()
  if not h:
    break
  if tiles:
    image, ox, oy = capture(h)
    speaking = []
    for person, (l, t, r, b) in list(tiles.items()):
      top = image[max(0, t - oy):max(0, t - oy) + 6, max(0, l - ox + 10):max(0, r - ox - 10)]
      if top.size and (np.abs(top.astype(int) - RING).sum(axis=2) < 30).mean() > 0.3:
        speaking.append(person)
    if time.time() - last_screen >= 10:
      last_screen = time.time()
      shot = Image.fromarray(np.ascontiguousarray(image))
      shot.resize((shot.width // 2, shot.height // 2)).save(
        os.path.join(screens, f'{last_screen:.0f}.jpg'), quality=60)
    now = ','.join(sorted(speaking))
    if now != last:
      log.write(f'{time.time():.2f}\t{now}\n')
      log.flush()
      last = now
  time.sleep(0.4)
log.write(f'{time.time():.2f}\tMEETING-ENDED\n')
