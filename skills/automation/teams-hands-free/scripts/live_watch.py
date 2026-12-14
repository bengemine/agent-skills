"""New Teams messages as they arrive, for `teams_chats.py watch`. Stdlib only; read-only on Teams.

Opens the same live connection the Teams web app uses (a WebSocket service called "trouter"), so Microsoft pushes
each message here. If that connection cannot be opened, the watch asks for new messages every few seconds instead
and keeps trying to get the live connection back. It never sends, marks as read, or reports the user as active.

A cursor ("<message id>:<id>.<id>") says what was already seen, so a watch started with --since misses nothing
that came while no watch was running.
"""
import base64
import gzip
import http.client
import json
import os
import signal
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

REGISTER_EVERY = 300    # seconds; Teams forgets a listener that does not renew
RECHECK_LIVE = 300      # plain re-read of the chats while live, in case a push was lost
REOPEN_AFTER = 2700     # sign-in passes last about an hour
QUIET_LIMIT = 80        # pings are answered every 30 s; silence this long means the line is dead
OVERLAP = 10_000        # ms; messages can arrive slightly out of order
REFUSED_LIMIT = 900     # Teams itself answering with errors this long is reported
VERSION = "49/25113001312"


class SignedOut(Exception):
  pass


class Refused(Exception):
  """Teams answered, with an error."""


class Offline(Exception):
  """No answer at all: no network, or the laptop just woke up."""


class WebSocket:
  """The small part of RFC 6455 this needs."""

  def __init__(self, url, headers):
    parts = urllib.parse.urlparse(url)
    raw = socket.create_connection((parts.hostname, parts.port or 443), timeout=30)
    self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname)
    key = base64.b64encode(os.urandom(16)).decode()
    lines = [f"GET {parts.path}?{parts.query} HTTP/1.1", f"Host: {parts.netloc}", "Upgrade: websocket",
             "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
    lines += [f"{k}: {v}" for k, v in headers.items()]
    self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
    self.buffer, self.partial = b"", b""
    while b"\r\n\r\n" not in self.buffer:
      self._more()
    head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
    if b" 101" not in head.split(b"\r\n")[0]:
      raise Refused("the live connection was not accepted")
    self.sock.settimeout(1)

  def _more(self):
    data = self.sock.recv(65536)
    if not data:
      raise Offline("the live connection closed")
    self.buffer += data

  def _send(self, kind, payload):
    size = len(payload)
    head = bytes([0x80 | kind])
    head += bytes([0x80 | size]) if size < 126 else bytes([0xFE]) + struct.pack("!H", size) if size < 65536 else bytes([0xFF]) + struct.pack("!Q", size)
    mask = os.urandom(4)
    self.sock.settimeout(30)
    self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    self.sock.settimeout(1)

  def send(self, text):
    self._send(1, text.encode())

  def _frame(self):
    """One whole frame from the buffer, or None if more bytes are needed."""
    b = self.buffer
    if len(b) < 2:
      return None
    size, at = b[1] & 0x7F, 2
    if size == 126:
      if len(b) < 4:
        return None
      size, at = struct.unpack("!H", b[2:4])[0], 4
    elif size == 127:
      if len(b) < 10:
        return None
      size, at = struct.unpack("!Q", b[2:10])[0], 10
    if len(b) < at + size:
      return None
    self.buffer = b[at + size:]
    return b[0] & 0x80, b[0] & 0x0F, b[at:at + size]

  def receive(self):
    """The next text, or None after a second with nothing."""
    while True:
      frame = self._frame()
      if frame is None:
        try:
          self._more()
        except (socket.timeout, ssl.SSLWantReadError):
          return None
        continue
      final, kind, payload = frame
      if kind == 8:
        raise Offline("the live connection closed")
      if kind == 9:
        self._send(10, payload)
      elif kind in (0, 1, 2):
        self.partial += payload
        if final:
          text, self.partial = self.partial, b""
          return text.decode("utf-8", "replace")

  def close(self):
    try:
      self.sock.close()
    except OSError:
      pass


class Line:
  """One live connection, registered for chat messages only (never calls, so the user's calls ring as before)."""

  def __init__(self, teams):
    self.T = teams
    self.id, self.id2 = str(uuid.uuid4()), str(uuid.uuid4())    # own ids per watch, so two watches do not push each other out
    self.token = guarded(teams.skype_token)
    status, reply = guarded(teams.redeem, json.loads(teams.CREDS.read_text())["refresh_token"],
                            teams.SKYPE_SCOPE if teams.WORK else teams.TEAMS_SCOPE)
    if status != 200:
      raise (SignedOut if reply.get("error") in ("invalid_grant", "interaction_required") else Refused)(str(reply.get("error", status)))
    self.bearer = reply["access_token"]
    self.info = json.loads(self.call(f"https://go.trouter.teams.microsoft.com/v4/a?epid={self.id}", "POST", {"x-skypetoken": self.token}, b""))
    query = dict(self.info.get("connectparams") or {})
    query.update(tc=json.dumps({"cv": "2024.23.01.2", "ua": "TeamsCDL", "hr": "", "v": VERSION}),
                 con_num=f"{int(time.time() * 1000)}_1", epid=self.id, auth="true", timeout="40")
    if self.info.get("ccid"):
      query["ccid"] = self.info["ccid"]
    query = "v=v4&" + urllib.parse.urlencode(query)
    base = self.info.get("socketio") or "https://go.trouter.teams.microsoft.com/"
    session = self.call(f"{base}socket.io/1/?{query}", headers={"X-Skypetoken": self.token}).split(":")[0]
    self.ws = WebSocket(f"{base}socket.io/1/websocket/{session}?{query}", {"X-Skypetoken": self.token})
    self.count = 1
    self.opened = self.heard = self.pinged = time.time()
    self.registered = 0

  @staticmethod
  def call(url, method="GET", headers=None, body=None):
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
      with urllib.request.urlopen(request, timeout=30) as reply:
        return reply.read().decode()
    except urllib.error.HTTPError as error:
      raise Refused(f"HTTP {error.code} from {urllib.parse.urlparse(url).netloc}")

  def registration(self, method):
    work = self.T.WORK
    base = "https://teams.microsoft.com/registrar/prod/V2/registrations" if work else "https://edge.skype.com/registrar/prod/v2/registrations"
    headers = {"Content-Type": "application/json", "X-Skypetoken": self.token, "x-ms-migration": "True", "Authorization": f"Bearer {self.bearer}"}
    # Personal signs up twice: the TFL one brings normal Teams chats, the other the old Skype-style ones.
    kinds = [(self.id, "TeamsCDLWebWorker_2.1", None)] if work else [
      (self.id, "TeamsCDLWebWorker_2.6", "TFL"), (self.id2, "TeamsCDLWebWorker_2.3", "")]
    for ident, template, product in kinds:
      if method == "DELETE":
        self.call(f"{base}/{ident}", "DELETE", headers)
        continue
      about = {"appId": "TeamsCDLWebWorker", "aesKey": "", "languageId": "en-US", "platform": "edge", "platformUIVersion": VERSION,
               "templateKey": template}
      if product is not None:
        about["productContext"] = product
      self.call(base, "POST", headers, json.dumps({
        "clientDescription": about, "registrationId": ident, "nodeId": "",
        "transports": {"TROUTER": [{"context": "", "path": self.info["surl"], "ttl": 900}]}}).encode())
    self.registered = time.time()

  def command(self, name, args=None):
    self.ws.send(f"5:{self.count}+::" + json.dumps({"name": name, **({"args": args} if args is not None else {})}))
    self.count += 1

  def next(self):
    """A new message (Teams' own dict), "lost" if Teams says it dropped something, or None after about a second."""
    now = time.time()
    if now - self.heard > QUIET_LIMIT:
      raise Offline("the live connection went quiet")
    if now - self.pinged > 30:
      self.pinged = now
      self.command("ping")
    if self.registered and now - self.registered > REGISTER_EVERY:
      self.registration("POST")
    frame = self.ws.receive()
    if not frame:
      return None
    self.heard = time.time()
    if frame[0] == "1":
      self.ws.send("5:::" + json.dumps({"name": "user.authenticate", "args": [{
        "headers": {"X-Ms-Test-User": "False", "Authorization": f"Bearer {self.bearer}", "X-MS-Migration": "True"},
        "connectparams": self.info.get("connectparams")}]}))
      self.registration("POST")
      return None
    try:
      data = json.loads(frame.split(":", 3)[3])
    except (ValueError, IndexError):
      return None
    if frame[0] == "5" and data.get("name") == "trouter.message_loss":
      self.command("trouter.processed_message_loss", data.get("args"))
      return "lost"
    return self.pushed(data) if frame[0] == "3" else None

  def pushed(self, request):
    given = {k.lower(): v for k, v in (request.get("headers") or {}).items()}
    back = {"trouter-client": '{"cd":0}'}      # without these headers Teams sends the same push again
    if "ms-cv" in given:
      back["MS-CV"] = given["ms-cv"] + ".0"
    if "trouter-request" in given:
      back["trouter-request"] = given["trouter-request"]
    self.ws.send("3:::" + json.dumps({"id": request.get("id"), "status": 200, "headers": back, "body": ""}))
    if not (request.get("url") or "").endswith("/messaging"):
      return None
    try:
      body = request.get("body") or ""
      if given.get("x-microsoft-skype-content-encoding") == "gzip":
        body = gzip.decompress(base64.b64decode(body)).decode()
      event = json.loads(body)
      if "cp" in event:
        event = json.loads(gzip.decompress(base64.b64decode(event["cp"])))
      elif "gp" in event:
        event = json.loads(base64.b64decode(event["gp"]))
    except (ValueError, OSError, EOFError):
      return "lost"
    return event.get("resource") if event.get("resourceType") == "NewMessage" else None   # edits and reactions are other types

  def close(self):
    try:
      self.registration("DELETE")
    except Exception:
      pass                  # it lapses by itself within 15 minutes
    self.ws.close()


def guarded(call, *args):
  """Runs a teams_chats function, which reports failure by sys.exit."""
  try:
    return call(*args)
  except SystemExit as error:
    text = str(error)
    raise (SignedOut if "Not signed in" in text or "invalid_grant" in text or "interaction_required" in text else Refused)(text[:150])


class Watch:
  def __init__(self, teams, chat_ids, since, mine):
    self.T, self.only, self.mine = teams, chat_ids, mine
    self.start, self.seen = 0, set()
    self.fresh = not since
    if since:
      base, _, ids = since.partition(":")
      self.start = int(base)
      self.seen = {int(i) for i in ids.split(".") if i}
    self.newest = max(self.seen | {self.start})

  def cursor(self):
    return f"{self.start}:{'.'.join(str(i) for i in sorted(self.seen) if i > self.start)}"

  def read(self, path):
    return guarded(self.T.msgapi, path)

  def take(self, chat_id, message, conv=None):
    """Prints one message, unless it was seen, is the user's own, or is not from a watched chat."""
    ident = str(message.get("id") or "")
    if not ident.isdigit() or int(ident) <= self.start or int(ident) in self.seen:
      return 0
    if not self.T.readable(chat_id) or (self.only and chat_id not in self.only):
      return 0
    sender = (message.get("from") or "").rsplit("/", 1)[-1]
    if message.get("messagetype") not in self.T.USER_MESSAGE_TYPES:
      return 0
    self.seen.add(int(ident))
    self.newest = max(self.newest, int(ident))
    if sender.lower() == self.me and not self.mine:
      return 0
    people = self.T.load_people()
    topic = message.get("threadtopic") or ((conv or {}).get("threadProperties") or {}).get("topic")
    print(json.dumps({"account": self.T.ACCOUNT, "chat_id": chat_id,
                      "chat": topic or people["names"].get(people["chats"].get(chat_id), ""),
                      "author": people["names"].get(sender) or message.get("imdisplayname") or "", "from": sender,
                      "content": self.T.strip_html(message.get("content")), "id": ident,
                      "timestamp": message.get("composetime") or message.get("originalarrivaltime") or ""}), flush=True)
    return 1

  def catch_up(self):
    """Reads what came since the cursor. Cheap: one chat list, then only the chats that changed."""
    self.me = guarded(self.T.my_id).lower()
    conversations = {c.get("id", ""): c for c in self.read("/users/ME/conversations?view=msnp24Equivalent&pageSize=50").get("conversations") or []}
    latest = {c: int(i) for c, conv in conversations.items() if str(i := (conv.get("lastMessage") or {}).get("id") or "").isdigit()}
    if self.fresh:                         # a first run starts from now: nothing older is printed
      self.start = self.newest = max(latest.values(), default=int(time.time() * 1000))
      self.fresh = False
      return 0
    printed = 0
    for chat_id in self.only or list(conversations):
      if chat_id in conversations and latest.get(chat_id, 0) <= self.start:
        continue
      if chat_id not in conversations and not self.only or not self.T.readable(chat_id):
        continue
      encoded = urllib.parse.quote(chat_id, safe="")
      page = self.read(f"/users/ME/conversations/{encoded}/messages?startTime=0&view=msnp24Equivalent&pageSize=50")
      for message in reversed(page.get("messages") or []):
        printed += self.take(chat_id, message, conversations.get(chat_id) or {})
    # Everything up to here has been read, so the cursor may move. Pushes alone never move it: one could be lost.
    self.start = max(self.start, max([self.newest, *latest.values()]) - OVERLAP)
    self.seen = {i for i in self.seen if i > self.start}
    return printed


def run(teams, chat_ids, every=20, once=False, since=None, mine=False):
  signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))      # so the listener is taken down when the watch is stopped
  watch, line = Watch(teams, chat_ids, since, mine), None
  next_read = next_live = refused_since = 0
  pause, settled, found, said_ready = 5, False, 0, False

  def stop(what):
    """Ends the watch with a last line saying why, and the cursor for the next one."""
    print(json.dumps({**what, "since": watch.cursor()}), flush=True)

  try:
    while True:
      now = time.time()
      try:
        if not line and now >= next_live:
          try:
            line, settled, next_read = Line(teams), False, 0
          except Refused as error:         # Teams may have changed the live connection: plain reads carry on
            next_live, pause = now + pause, min(pause * 2, 600)
            print(f"live connection refused ({error}); checking every {every} s", file=sys.stderr, flush=True)
        if line and line.registered and not settled and now - line.opened > 15:
          settled, next_read = True, 0     # pushes can start a few seconds after connecting
        if now >= next_read:
          found += watch.catch_up()
          next_read = now + (RECHECK_LIVE if line else every)
          refused_since = 0
          if not said_ready:
            said_ready = True
            print(f"watching ({'live' if line else 'every %d s' % every})", file=sys.stderr, flush=True)
        if line and said_ready:
          message = line.next()
          if message == "lost":
            next_read = min(next_read, time.time() + 3)
          elif message:
            found += watch.take(message.get("to") or (message.get("conversationLink") or "").rsplit("/", 1)[-1], message)
          if settled:
            pause = 5
          if time.time() - line.opened > REOPEN_AFTER:
            line.close()
            line = None
        elif not found:
          time.sleep(1)
      except SignedOut as error:
        stop({"signed_out": str(error), "account": teams.ACCOUNT})
        return
      except Refused as error:
        if line:
          line.ws.close()
          line, next_live = None, now + pause
        refused_since = refused_since or now
        next_read = now + every
        if now - refused_since > REFUSED_LIMIT:
          stop({"check_failed": str(error), "account": teams.ACCOUNT})
          return
      except (Offline, OSError, ValueError, KeyError, http.client.HTTPException):
        if line:
          line.ws.close()
          line = None
        next_live, next_read, pause = now + pause, now + pause, min(pause * 2, 60)
      if once and found:
        deadline = time.time() + 1.5       # people often send two or three lines in a row
        while line and time.time() < deadline:
          try:
            message = line.next()
            if message and message != "lost":
              watch.take(message.get("to") or (message.get("conversationLink") or "").rsplit("/", 1)[-1], message)
          except (Offline, Refused, OSError):
            break
        stop({"restart": True, "account": teams.ACCOUNT})
        return
  finally:
    if line:
      line.close()
