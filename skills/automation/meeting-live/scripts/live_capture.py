"""Record the call audio (what the speakers play) and the microphone until the call ends.

Run with Windows Python. Usage: python live_capture.py <output folder> [part minutes, default 0.25 = 15 seconds]
A new pair of WAV files starts every part, so finished parts can be transcribed during the call.
Stops when the Teams meeting window has been closed for 90 seconds, after 3 minutes with no call sound,
or when a file named STOP appears in the folder. The window check matters most: any app playing sound
counts as call sound, so silence alone can keep recording long after the call.
"""
import array
import ctypes
import datetime
import os
import sys
import threading
import time
import wave

import pyaudiowpatch as pa

folder = sys.argv[1]
part_seconds = float(sys.argv[2] if len(sys.argv) > 2 else 0.25) * 60
QUIET_LIMIT = 180
WINDOW_GONE_LIMIT = 90  # long enough to leave and rejoin a Teams call
audio = pa.PyAudio()
wasapi = audio.get_host_api_info_by_type(pa.paWASAPI)
speaker = audio.get_device_info_by_index(wasapi['defaultOutputDevice'])
loopback = next(d for d in audio.get_loopback_device_info_generator() if speaker['name'] in d['name'])
mic = audio.get_device_info_by_index(wasapi['defaultInputDevice'])
stop = threading.Event()
last_call_sound = time.time()


def teams_meeting_open():
  found = []

  def check(window, _):
    length = ctypes.windll.user32.GetWindowTextLengthW(window)
    title = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(window, title, length + 1)
    if title.value.startswith('Meeting in ') and 'Microsoft Teams' in title.value:
      found.append(window)
    return True
  ctypes.windll.user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(check), 0)
  return bool(found)


def open_part(start, name, channels, rate):
  out = wave.open(os.path.join(folder, f'{start:%Y%m%d-%H%M%S}-{name}.wav'), 'wb')
  out.setnchannels(channels)
  out.setsampwidth(2)
  out.setframerate(rate)
  return out


def record(device, name, is_call):
  global last_call_sound
  channels = max(1, min(2, device['maxInputChannels']))
  rate = int(device['defaultSampleRate'])
  stream = audio.open(format=pa.paInt16, channels=channels, rate=rate, input=True,
                      input_device_index=device['index'], frames_per_buffer=rate // 10)
  part_start = datetime.datetime.now()
  out = open_part(part_start, name, channels, rate)
  start, written = time.time(), 0
  while not stop.is_set():
    if time.time() - start >= part_seconds:
      out.close()
      part_start = datetime.datetime.now()
      out = open_part(part_start, name, channels, rate)
      start, written = time.time(), 0
    available = stream.get_read_available()
    if available:
      data = stream.read(available, exception_on_overflow=False)
      out.writeframes(data)
      written += available
      if is_call and max(map(abs, array.array('h', data)), default=0) > 300:
        last_call_sound = time.time()
    # Loopback sends nothing while the call is silent; write silence so times stay true.
    behind = int((time.time() - start) * rate) - written
    if not available and behind > rate // 2:
      out.writeframes(b'\0' * (behind * channels * 2))
      written += behind
    time.sleep(0.05)
  stream.close()
  out.close()


print(f'Started {datetime.datetime.now():%H:%M:%S}: {loopback["name"]} + {mic["name"]}', flush=True)
threads = [threading.Thread(target=record, args=(loopback, 'call', True)),
           threading.Thread(target=record, args=(mic, 'mic', False))]
for t in threads:
  t.start()
# A call outside Teams never shows the window, so then only silence ends the recording.
window_seen, window_last_open = False, time.time()
while not stop.is_set():
  time.sleep(2)
  if teams_meeting_open():
    window_seen, window_last_open = True, time.time()
  window_gone = window_seen and time.time() - window_last_open > WINDOW_GONE_LIMIT
  if os.path.exists(os.path.join(folder, 'STOP')) or window_gone or time.time() - last_call_sound > QUIET_LIMIT:
    print(f'Ending: {"Teams meeting window closed" if window_gone else "no call sound or STOP"}', flush=True)
    stop.set()
for t in threads:
  t.join()
open(os.path.join(folder, 'DONE'), 'w').close()
print(f'Finished {datetime.datetime.now():%H:%M:%S}', flush=True)
