#!/usr/bin/env python3
"""Sign in to, find, read and send to the user's Teams chats. Python stdlib; the personal browser sign-in also uses Node, Playwright and Chrome.

Each command runs on the personal account (teams.live.com), or on the work account
(an organization account) when --work is anywhere in the command.

Nothing personal lives in the skill folder. Per-user settings are in
~/.config/teams-hands-free/config.json (email, draft_with; the work account's under "work");
the logins and the people lists live under the user's home too.

Groups are found live by name. 1:1 chats have no name in Teams' chat list, so a
people list (name -> 1:1 chat) is kept and fills itself: a chat it has not seen is
named from messages the other person posted, there or in any other chat.

  teams_chats.py login                  personal fallback when the browser cannot run: prints a sign-in link; then `login \"<URL of the authv2?code= request>\"` finishes it
                                        work: device-code sign-in (run in background; prints a link and code)
  teams_chats.py login-browser          personal: opens a sign-in window in the kept profile, then finishes by itself
  teams_chats.py renew                  personal: keeps the sign-in alive from cron; silent while the browser profile's session is alive
  teams_chats.py status                 signed in? renews the session token if it is close to expiry
  teams_chats.py find <name>            groups and people; newest first
  teams_chats.py history <chat-id> [--limit N]
  teams_chats.py send <chat-id> <text> [--quote <message-id>]   --quote replies under a quote of that message
  teams_chats.py send-file <chat-id> <path> [--text <text>]
  teams_chats.py new-group <name> <member-id>...   named group chat; ids are the 8:... form from the people index
  teams_chats.py edit <chat-id> <message-id> <text>
  teams_chats.py delete <chat-id> <message-id>
  teams_chats.py last                   the last chat sent to, on either account
  teams_chats.py index                  builds or refreshes the people index from every chat (slow)
  teams_chats.py new-test-chat          makes a "test conv" group with only the user in it; prints its id
  teams_chats.py watch [chat-id...] [--once] [--since CURSOR] [--every N] [--mine]   waits for new messages from others, live; never sends
"""
import gzip
import hashlib
import html
import json
import os
import base64
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Read at import so converse.py, which imports this file, takes the same flag.
WORK = "--work" in sys.argv
if WORK:
  sys.argv.remove("--work")
ACCOUNT = "work" if WORK else "personal"
PREFIX = "work-" if WORK else ""

DATA = Path.home() / ".local/share/teams-hands-free"
PEOPLE = DATA / f"{PREFIX}people.json"
LAST_SEND = DATA / "last-send.json"
CREDS = Path.home() / f".config/teams-hands-free/{PREFIX}credentials.json"
CONFIG = Path.home() / ".config/teams-hands-free/config.json"
PENDING_LOGIN = Path.home() / f".config/teams-hands-free/{PREFIX}pending-login.json"
LOGIN_REDIRECT = "https://teams.live.com/v2/authv2"  # the Teams web app's own sign-in return address; Microsoft sends the sign-in code there
MSGAPI = "https://msgapi.teams.live.com/v1"  # the work account's server comes with its session token
READABLE_SUFFIXES = ("@thread.v2", "@thread.skype", "@p2p.thread.skype", "@unq.gbl.spaces")
ONE_ON_ONE = ("19:uni01_",)
WORK_ONE_ON_ONE = "@unq.gbl.spaces"  # 19:<user id>_<user id>@unq.gbl.spaces
USER_MESSAGE_TYPES = {"Text", "RichText", "RichText/Html", "RichText/Media_CallRecording"}

# Sign-in, as the Teams apps do it: device code -> refresh token -> token for the Skype chat
# service -> session ("skype") token that every chat call sends.
if WORK:
  CLIENT_ID = "1fec8e78-bce4-4aaf-ab1b-5451cc387264"  # Microsoft's Teams desktop app
  LOGIN = "https://login.microsoftonline.com/organizations/oauth2/v2.0"
  TEAMS_SCOPE = SKYPE_SCOPE = "https://api.spaces.skype.com/.default openid profile offline_access"
  AUTHZ = "https://teams.microsoft.com/api/authsvc/v1.0/authz"
else:
  CLIENT_ID = "4b3e8f46-56d3-427f-b1e2-d239b2ea6bca"  # Microsoft's Teams web app (the ID the browser sign-in actually uses)
  LOGIN = "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/oauth2/v2.0"
  TEAMS_SCOPE = "service::api.fl.teams.microsoft.com::MBI_SSL openid profile offline_access"
  SKYPE_SCOPE = "service::api.fl.spaces.skype.com::MBI_SSL openid profile offline_access"
  AUTHZ = "https://teams.live.com/api/auth/v1.0/authz/consumer"
RENEW_BEFORE = 300
SIGN_IN = f"Run: teams_chats.py{' --work' if WORK else ''} login"

# The personal account signs in through the Teams web app, and Microsoft gives a browser-app
# (SPA) refresh token a fixed 24 hours that using it does not extend. So once a day the same
# top-level sign-in page is opened in a kept browser profile; while that profile's Microsoft
# session cookie is alive it returns a new code on its own, with no password.
AUTH_MAX_AGE = 20 * 3600  # re-authorize a little before the 24-hour refresh token dies
PROFILE = DATA / "chrome-profile"
BROWSER_LOGIN = Path(__file__).with_name("browser_login.cjs")
RENEW_TIMEOUT = 60
SIGN_IN_BROWSER = f"Run: teams_chats.py{' --work' if WORK else ''} login-browser"

# Files go where the Teams app puts them: the sender's OneDrive, through its consumer API
# ("Vroom"), with the scope and auth scheme the Teams web app's own config names. The work
# account's OneDrive is reached through Microsoft Graph.
if WORK:
  ONEDRIVE, ONEDRIVE_SCOPE = "https://graph.microsoft.com/v1.0/me", "https://graph.microsoft.com/.default openid profile offline_access"
else:
  ONEDRIVE, ONEDRIVE_SCOPE = "https://api.onedrive.com/v1.0", "service::lw.onedrive.com::MBI_SSL openid profile offline_access"
CHAT_FILES = "Microsoft Teams Chat Files"
PERSONAL_CONTENT = "https://my.microsoftpersonalcontent.com/personal"
MAX_FILE_MB = 100

# Optional: a local reader that keeps a connection to Teams open and answers reads on this socket (Cortex runs one in its
# Teams watch). Reads go through it when it answers and straight to Teams when it does not. Nothing is ever sent through it.
READER = Path.home() / ".cache/teams-fast/read.sock"


def http(url, data=None, headers=None, form=False, method=None, timeout=40):
  """Returns (status, parsed JSON body). data is raw bytes, or a dict sent as a form or as JSON."""
  body = None
  headers = dict(headers or {})
  if isinstance(data, bytes):
    body = data
    headers["Content-Type"] = "application/octet-stream"
  elif data is not None:
    if form:
      body = urllib.parse.urlencode(data).encode()
      headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
      body = json.dumps(data).encode()
      headers["Content-Type"] = "application/json"
  headers.setdefault("Accept-Encoding", "gzip")    # the full chat list is several MB without it
  request = urllib.request.Request(url, data=body, headers=headers, method=method or ("POST" if body is not None else "GET"))
  plain = lambda reply: (gzip.decompress(reply.read()) if reply.headers.get("Content-Encoding") == "gzip" else reply.read()).decode()
  try:
    with urllib.request.urlopen(request, timeout=timeout) as response:
      raw = plain(response)
      return response.status, json.loads(raw) if raw else {}
  except urllib.error.HTTPError as error:
    raw = plain(error)
    try:
      return error.code, json.loads(raw) if raw else {}
    except ValueError:
      return error.code, {"message": raw[:200]}


def setting(key):
  config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
  if WORK:
    config = config.get("work") or {}
  if not config.get(key):
    sys.exit(f"Missing '{key}'{' under work' if WORK else ''} in {CONFIG}. Ask the user for it and add it.")
  return config[key]




# ---------- sign-in ----------

def save_creds(creds):
  CREDS.parent.mkdir(parents=True, exist_ok=True)
  os.chmod(CREDS.parent, 0o700)
  tmp = CREDS.with_suffix(".tmp")
  tmp.write_text(json.dumps(creds, indent=1))
  os.chmod(tmp, 0o600)
  tmp.replace(CREDS)


def redeem(refresh_token, scope):
  # The personal account's client is a browser app: Microsoft only redeems its tokens when the call names the browser origin.
  headers = None if WORK else {"Origin": "https://teams.live.com"}
  return http(f"{LOGIN}/token", {"client_id": CLIENT_ID, "grant_type": "refresh_token",
                                 "refresh_token": refresh_token, "scope": scope}, headers=headers, form=True)


def mint(refresh_token):
  """Refresh token -> new session token. Saves and returns the credentials."""
  status, body = redeem(refresh_token, SKYPE_SCOPE)
  if status != 200:
    sys.exit(f"Sign-in renewal failed ({body.get('error', status)}). {SIGN_IN}")
  status, authz = http(AUTHZ, {}, {"Authorization": f"Bearer {body['access_token']}", "Accept": "application/json; ver=1.0"})
  if WORK:
    token, ttl = (authz.get("tokens") or {}).get("skypeToken"), (authz.get("tokens") or {}).get("expiresIn")
  else:
    token, ttl = (authz.get("skypeToken") or {}).get("skypetoken"), (authz.get("skypeToken") or {}).get("skypeTokenExpiresIn")
  if status != 200 or not token:
    sys.exit(f"Could not get a Teams session token (HTTP {status}). {SIGN_IN}")
  creds = {"refresh_token": body.get("refresh_token") or refresh_token,
           "skype_token": token, "expires_at": int(time.time()) + int(ttl or 21600)}
  if CREDS.exists():
    try:
      old = json.loads(CREDS.read_text())
    except ValueError:
      old = {}
    if old.get("auth_at"):
      creds["auth_at"] = old["auth_at"]
  if WORK:
    creds["msgapi"] = authz["regionGtms"]["chatService"] + "/v1"
  save_creds(creds)
  return creds


def skype_token():
  if not CREDS.exists():
    sys.exit(f"Not signed in. {SIGN_IN}")
  creds = json.loads(CREDS.read_text())
  if creds["expires_at"] - time.time() < RENEW_BEFORE:
    creds = mint(creds["refresh_token"])
  return creds["skype_token"]


def onedrive_token():
  """A fresh OneDrive token from the same login; it is not stored."""
  skype_token()
  creds = json.loads(CREDS.read_text())
  status, body = redeem(creds["refresh_token"], ONEDRIVE_SCOPE)
  if status != 200:
    sys.exit(f"Could not get a OneDrive token ({body.get('error', status)}). {SIGN_IN}")
  creds["refresh_token"] = body.get("refresh_token") or creds["refresh_token"]
  save_creds(creds)
  return body["access_token"]


def my_id():
  claims = skype_token().split(".")[1]
  claims += "=" * (-len(claims) % 4)
  return "8:" + json.loads(base64.urlsafe_b64decode(claims))["skypeid"]


def begin_login():
  """Writes a PKCE sign-in request to PENDING_LOGIN and returns its address."""
  verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b"=").decode()
  challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
  state = base64.urlsafe_b64encode(os.urandom(12)).rstrip(b"=").decode()
  PENDING_LOGIN.parent.mkdir(parents=True, exist_ok=True)
  os.chmod(PENDING_LOGIN.parent, 0o700)
  PENDING_LOGIN.write_text(json.dumps({"verifier": verifier, "state": state}))
  os.chmod(PENDING_LOGIN, 0o600)
  return f"{LOGIN}/authorize?" + urllib.parse.urlencode({
    "client_id": CLIENT_ID, "response_type": "code", "redirect_uri": LOGIN_REDIRECT, "scope": TEAMS_SCOPE,
    "response_mode": "query", "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    "login_hint": setting("email")})


def login(landed=None):
  """Personal: the browser sign-in the Teams web app itself uses. Since Nov 2026 Microsoft refuses a
  personal account's approval of a device code for this client, so the user signs in on a normal
  Microsoft page and pastes back the address the browser lands on. Work: device code still works."""
  if WORK:
    return device_login()
  if landed is None:
    print(json.dumps({"open": begin_login(), "account": setting("email"),
                      "then": "sign in with DevTools open on the Network tab (Preserve log on), copy the URL of the request starting authv2?code=, then run: teams_chats.py login \"<that URL>\""}))
    return
  if not PENDING_LOGIN.exists():
    sys.exit("No sign-in is waiting. Run: teams_chats.py login")
  pending = json.loads(PENDING_LOGIN.read_text())
  parsed = urllib.parse.urlparse(landed.strip())
  params = dict(urllib.parse.parse_qsl(parsed.query))
  params.update(dict(urllib.parse.parse_qsl(parsed.fragment)))
  if params.get("error"):
    sys.exit(f"Sign-in failed: {params['error']}: {params.get('error_description', '')}")
  if "code" not in params:
    sys.exit("That address has no sign-in code. Paste the full address the browser landed on after signing in.")
  if params.get("state") != pending["state"]:
    sys.exit("That address belongs to an older sign-in attempt. Run: teams_chats.py login")
  status, body = http(f"{LOGIN}/token", {
    "client_id": CLIENT_ID, "grant_type": "authorization_code", "code": params["code"], "redirect_uri": LOGIN_REDIRECT,
    "code_verifier": pending["verifier"], "scope": TEAMS_SCOPE}, headers={"Origin": "https://teams.live.com"}, form=True)
  if status != 200:
    sys.exit(f"Sign-in failed: {body.get('error_description', body.get('message', status))}")
  PENDING_LOGIN.unlink()
  save_creds({"refresh_token": body["refresh_token"], "skype_token": "", "expires_at": 0,
              "auth_at": int(time.time())})  # keep the sign-in even if the next step fails
  mint(body["refresh_token"])
  print("signed in")


def device_login():
  status, code = http(f"{LOGIN}/devicecode", {"client_id": CLIENT_ID, "scope": TEAMS_SCOPE}, form=True)
  if status != 200:
    sys.exit(f"Device code request failed: {code.get('error_description', status)}")
  print(json.dumps({"open": f"{code['verification_uri']}?otc={code['user_code']}", "code": code["user_code"],
                    "account": setting("email")}), flush=True)
  wait = int(code.get("interval", 5))
  deadline = time.time() + int(code.get("expires_in", 900))
  while time.time() < deadline:
    time.sleep(wait)
    status, body = http(f"{LOGIN}/token", {"client_id": CLIENT_ID, "device_code": code["device_code"],
                                           "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}, form=True)
    if status == 200:
      save_creds({"refresh_token": body["refresh_token"], "skype_token": "", "expires_at": 0,
                  "auth_at": int(time.time())})
      mint(body["refresh_token"])
      print("signed in")
      return
    error = body.get("error")
    if error == "slow_down":
      wait += 5
    elif error == "expired_token":
      break
    elif error != "authorization_pending":
      sys.exit(f"Sign-in failed: {error or status}")
  sys.exit("Sign-in code expired before approval.")


def find_node():
  node = shutil.which("node")
  if node:
    return node
  # cron runs with a bare PATH, and nvm keeps node outside it.
  versions = sorted((Path.home() / ".nvm/versions/node").glob("*/bin/node"), reverse=True)
  return str(versions[0]) if versions else None


def browser_authorize(url, timeout, headed=False):
  """Opens url in the kept browser profile and returns the address carrying ?code=; while the
  profile's Microsoft session is alive it lands there without asking for a password."""
  node = find_node()
  if not node:
    return {"error": "node not found"}
  env = dict(os.environ, NODE_PATH=str(Path(node).parent.parent / "lib/node_modules"))
  command = [node, str(BROWSER_LOGIN), url, str(PROFILE), str(timeout),
             "headed" if headed else "headless", setting("email")]
  try:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout + 60, env=env)
  except subprocess.TimeoutExpired:
    return {"error": "browser timed out"}
  for line in reversed(result.stdout.splitlines()):
    try:
      return json.loads(line)
    except ValueError:
      continue
  return {"error": (result.stderr or result.stdout or "browser produced no result").strip()[:300]}


def browser_login():
  """One interactive sign-in in the kept profile; after this, renew works on its own."""
  if WORK:
    return device_login()
  outcome = browser_authorize(begin_login(), 600, headed=True)
  if outcome.get("url") and "code=" in outcome["url"]:
    return login(outcome["url"])
  sys.exit(f"Sign-in did not finish in the browser window ({outcome.get('error') or outcome.get('url')}).")


def renew():
  """Mints a fresh 24-hour personal sign-in. Called from cron; silent while the browser profile's
  Microsoft session is still alive."""
  if WORK:
    sys.exit("The work sign-in lasts 90 days. Nothing to renew.")
  try:
    creds = json.loads(CREDS.read_text())
  except (OSError, ValueError):
    creds = {}
  if creds.get("refresh_token") and time.time() - (creds.get("auth_at") or 0) < AUTH_MAX_AGE:
    try:
      show_status()
      return
    except SystemExit:
      print("The stored sign-in stopped renewing; opening the browser for a new one.", file=sys.stderr)
  outcome = browser_authorize(begin_login(), RENEW_TIMEOUT)
  if outcome.get("url") and "code=" in outcome["url"]:
    return login(outcome["url"])
  if outcome.get("needs_login"):
    print(json.dumps({"signed_in": False, "needs_login": True, "then": SIGN_IN_BROWSER}))
    sys.exit(1)
  sys.exit(f"Browser sign-in failed: {outcome.get('error') or outcome.get('url')}")


def show_status():
  token = skype_token()
  creds = json.loads(CREDS.read_text())
  left = int((creds["expires_at"] - time.time()) / 60)
  print(json.dumps({"signed_in": bool(token), "session_minutes_left": left}))


# ---------- chat service ----------

def chat_headers():
  token = skype_token()
  if WORK:
    return {"Authentication": f"skypetoken={token}", "X-Skypetoken": token, "Accept": "application/json"}
  # The ms-ic3 header makes old Skype-style chats readable; normal Teams chats accept it too.
  return {"X-Skypetoken": token, "ms-ic3-additional-product": "Sfl", "Accept": "application/json"}


def chat_url(path):
  """Call after chat_headers(): a renewed work session can move to another server."""
  return (json.loads(CREDS.read_text())["msgapi"] if WORK else MSGAPI) + path


def ask_reader(question):
  """The local reader's answer, or None when there is none."""
  if not READER:
    return None
  try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
      s.settimeout(1)
      s.connect(str(READER))
      s.settimeout(30)
      s.sendall(json.dumps({**question, "work": WORK}).encode() + b"\n")
      reply = json.loads(s.makefile("rb").readline())
  except (OSError, ValueError):
    return None
  return None if reply.get("failed") else reply


def msgapi(path, body=None, method=None):
  if body is None and method is None:
    reply = ask_reader({"op": "get", "path": path})
    if reply and reply.get("status", 500) < 400:
      return reply["data"]
  headers = chat_headers()
  status, data = http(chat_url(path), body, headers, method=method)
  if status >= 400:
    sys.exit(f"Teams call failed: {data.get('message') or f'HTTP {status}'}")
  return data


def readable(chat_id):
  return chat_id.endswith(READABLE_SUFFIXES)


def strip_html(content):
  if not content:
    return ""
  text = content
  for tag in ("<br>", "<br/>", "<br />", "</p>", "</div>"):
    text = text.replace(tag, "\n")
  out = []
  skip = False
  for ch in text:
    if ch == "<":
      skip = True
    elif ch == ">":
      skip = False
    elif not skip:
      out.append(ch)
  text = html.unescape("".join(out))
  return "\n".join(line.strip() for line in text.splitlines()).strip()


def attached_files(msg):
  raw = (msg.get("properties") or {}).get("files") or "[]"
  try:
    files = json.loads(raw) if isinstance(raw, str) else raw
  except ValueError:
    return []
  return [{"name": f.get("fileName") or f.get("title") or "",
           "url": (f.get("fileInfo") or {}).get("shareUrl") or f.get("objectUrl") or ""} for f in files]


def messages(chat_id, limit):
  encoded = urllib.parse.quote(chat_id, safe="")
  data = msgapi(f"/users/ME/conversations/{encoded}/messages?startTime=0&view=msnp24Equivalent&pageSize={limit}")
  out = []
  for msg in data.get("messages") or []:
    if msg.get("messagetype") and msg["messagetype"] not in USER_MESSAGE_TYPES:
      continue
    entry = {"id": msg.get("id") or "", "author": msg.get("imdisplayname") or "",
             "from": (msg.get("from") or "").rsplit("/", 1)[-1],
             "content": strip_html(msg.get("content")),
             "timestamp": msg.get("composetime") or msg.get("originalarrivaltime") or ""}
    files = attached_files(msg)
    if files:
      entry["files"] = files
    out.append(entry)
  return out[:limit]


def each_conversation():
  path = "/users/ME/conversations?view=msnp24Equivalent&pageSize=500"
  for _ in range(8):
    data = msgapi(path)
    yield from data.get("conversations") or []
    link = urllib.parse.urlparse((data.get("_metadata") or {}).get("backwardLink") or "")
    base = urllib.parse.urlparse(chat_url(""))
    if link.netloc != base.netloc:
      return
    path = link.path.removeprefix(base.path) + "?" + link.query


# ---------- people and groups ----------

def is_one_on_one(chat_id):
  return chat_id.startswith(ONE_ON_ONE) or chat_id.endswith(("@p2p.thread.skype", WORK_ONE_ON_ONE))


def load_people():
  data = json.loads(PEOPLE.read_text()) if PEOPLE.exists() else {}
  return {"chats": data.get("chats", {}), "names": data.get("names", {}), "groups": data.get("groups", {})}


def save_people(people):
  DATA.mkdir(parents=True, exist_ok=True)
  PEOPLE.write_text(json.dumps(people, indent=1))


def other_members(chat_id, me):
  if chat_id.endswith(WORK_ONE_ON_ONE):
    return [f"8:orgid:{user}" for user in chat_id[3:].split("@")[0].split("_") if f"8:orgid:{user}" != me]
  encoded = urllib.parse.quote(chat_id, safe="")
  for attempt in range(4):
    headers = chat_headers()
    status, thread = http(chat_url(f"/threads/{encoded}?view=msnp24Equivalent"), headers=headers)
    if status == 200:
      return [m["id"] for m in thread.get("members") or [] if m["id"] != me and m["id"].startswith("8:")]
    time.sleep(2 * (attempt + 1))
  return []


def untitled_group(conv):
  return not is_one_on_one(conv["id"]) and readable(conv["id"]) and not (conv.get("threadProperties") or {}).get("topic")


MEMBER_NAME = re.compile(r"<id>(8:[^<]+)</id>\s*<friendlyName>([^<]+)</friendlyName>")


def learn_names(people, chat_id):
  """Records the name of everyone who posted or was added recently in this chat."""
  encoded = urllib.parse.quote(chat_id, safe="")
  headers = chat_headers()
  status, data = http(chat_url(f"/users/ME/conversations/{encoded}/messages?startTime=0&view=msnp24Equivalent&pageSize=100"),
                      headers=headers)
  for msg in data.get("messages") or [] if status == 200 else []:
    sender = (msg.get("from") or "").rsplit("/", 1)[-1]
    if sender and msg.get("imdisplayname"):
      people["names"][sender] = msg["imdisplayname"]
    # "Added to the chat" notices name people who never posted.
    for member, name in MEMBER_NAME.findall(msg.get("content") or ""):
      people["names"].setdefault(member, html.unescape(name))


def learn_new_chats(people, conversations):
  """Adds 1:1 chats and untitled groups not seen before. Returns the 1:1 chats whose person still has no name."""
  me = my_id()
  unnamed = []
  for conv in conversations:
    chat_id = conv["id"]
    if untitled_group(conv) and chat_id not in people["groups"]:
      # Named in Teams by its members, so kept with its members' ids.
      people["groups"][chat_id] = other_members(chat_id, me)
      if any(member not in people["names"] for member in people["groups"][chat_id]):
        learn_names(people, chat_id)
    if not is_one_on_one(chat_id) or chat_id in people["chats"]:
      continue
    person = next(iter(other_members(chat_id, me)), None)
    # Saved even when empty (only the user is left), so the chat is not checked again.
    people["chats"][chat_id] = person
    if not person:
      continue
    if person not in people["names"]:
      learn_names(people, chat_id)
    if person not in people["names"]:
      unnamed.append(chat_id)
  save_people(people)
  return unnamed


def id_name(person):
  """The readable part of a Skype-style id (8:live:jane.doe_7 -> jane.doe_7), for someone with no
  known name. Work ids are bare numbers, so they give none."""
  if not person or not person.startswith("8:") or person.startswith("8:orgid:"):
    return None
  return person.removeprefix("8:").removeprefix("live:")


def last_activity(conv):
  last = conv.get("lastMessage") or {}
  return last.get("composetime") or last.get("originalarrivaltime") or ""


def find(query):
  quick = ask_reader({"op": "names", "q": query})
  if quick and quick.get("matches"):
    print(json.dumps({"matches": quick["matches"]}, indent=1))
    return
  words = query.lower().split()
  matches = lambda name: name and all(w in name.lower() for w in words)
  conversations = list(each_conversation())
  people = load_people()
  unnamed = learn_new_chats(people, conversations)
  hits = []
  for conv in conversations:
    chat_id = conv["id"]
    topic = (conv.get("threadProperties") or {}).get("topic")
    if topic and not is_one_on_one(chat_id) and matches(topic):
      hits.append({"name": topic, "type": "group", "id": chat_id, "last": last_activity(conv)})
    elif is_one_on_one(chat_id):
      person = people["chats"].get(chat_id)
      name = people["names"].get(person) or id_name(person)
      if matches(name):
        hit = {"name": name, "type": "person", "id": chat_id, "last": last_activity(conv)}
        if person not in people["names"]:
          hit["name_from_id"] = True
        hits.append(hit)
    elif people["groups"].get(chat_id):
      known = [n for n in (people["names"].get(m) or id_name(m) for m in people["groups"][chat_id]) if n]
      unknown = len(people["groups"][chat_id]) - len(known)
      name = ", ".join(known + ([f"{unknown} more"] if unknown else []))
      if known and matches(name):
        hits.append({"name": name, "type": "untitled group", "id": chat_id, "last": last_activity(conv)})
  hits.sort(key=lambda c: c["last"], reverse=True)
  result = {"matches": hits}
  if not hits and unnamed:
    result["note"] = (f"{len(unnamed)} 1:1 chat(s) have no name yet. `index` reads every chat for names; "
                      "if that leaves them unnamed, their names appear once they post.")
  print(json.dumps(result, indent=1))


def index():
  """Reads every chat once to name everyone the user can see and refresh untitled groups' members. Slow (minutes)."""
  conversations = list(each_conversation())
  people = load_people()
  people["groups"] = {}  # re-read, in case members changed
  learn_new_chats(people, conversations)
  for conv in conversations:
    if conv["id"].startswith("19:"):
      learn_names(people, conv["id"])
  save_people(people)
  unnamed = [c for c, person in people["chats"].items() if person and person not in people["names"]]
  print(json.dumps({"people": sum(1 for person in people["chats"].values() if person) - len(unnamed),
                    "untitled_groups": len(people["groups"]), "unnamed_people": len(unnamed)}))


URL = re.compile(r"\[([^\]]+)\]\((https?://[^\s)<]+)\)|https?://[^\s<]+")


def linkify(escaped):
  """Teams shows a URL as a link only when the sender wraps it in this anchor; the app does it while
  typing, so a bare URL sent here stays plain text. [text](url) shows the text as the link.
  Sentence punctuation after a bare URL stays outside."""
  def anchor(url, shown):
    return (f'<a href="{url}" itemtype="http://schema.skype.com/HyperLink" rel="noreferrer noopener" '
            f'title="{url}" target="_blank">{shown}</a>')
  def wrap(match):
    if match.group(2):
      return anchor(match.group(2), match.group(1))
    url = match.group(0)
    tail = ""
    while url[-1] in ".,;:!?)":
      url, tail = url[:-1], url[-1] + tail
    return anchor(url, url) + tail
  return URL.sub(wrap, escaped)


BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)


def bolden(escaped):
  """**text** in the message becomes bold, the one bit of formatting a caution line needs."""
  return BOLD.sub(r"<b>\1</b>", escaped)


MENTION = re.compile(r"@\[([^\]]+)\]")


def tag(escaped, properties, chat_id=None):
  """@[Full Name] becomes a real Teams mention that shows only the first name, as people write it.
  The full name must match the people index exactly, because Teams needs the person's 8:... id.
  @[Everyone] in a group chat becomes the Everyone mention that notifies every member."""
  ids = {name: pid for pid, name in load_people()["names"].items()}
  found = []
  def wrap(match):
    name = html.unescape(match.group(1))
    if name.lower() == "everyone":
      if not chat_id or is_one_on_one(chat_id):
        sys.exit("@[Everyone] only works in a group chat; nothing was sent.")
      found.append({"@type": "http://schema.skype.com/Mention", "itemid": str(len(found)),
                    "mri": chat_id, "mentionType": "everyone", "displayName": "Everyone"})
      return (f'<span itemscope="" itemtype="http://schema.skype.com/Mention" '
              f'itemid="{len(found) - 1}">Everyone</span>')
    if name not in ids:
      sys.exit(f"No one named '{name}' in the people index; nothing was sent.")
    shown = name.split()[0]
    found.append({"@type": "http://schema.skype.com/Mention", "itemid": str(len(found)),
                  "mri": ids[name], "mentionType": "person", "displayName": shown})
    return (f'<span itemscope="" itemtype="http://schema.skype.com/Mention" '
            f'itemid="{len(found) - 1}">{html.escape(shown)}</span>')
  escaped = MENTION.sub(wrap, escaped)
  if found:
    properties["mentions"] = json.dumps(found)
  return escaped


def quoted(chat_id, message_id):
  """The quote box Teams puts above a reply: the quoted message's sender, time and text."""
  encoded = urllib.parse.quote(chat_id, safe="")
  page = msgapi(f"/users/ME/conversations/{encoded}/messages?pageSize=200&view=msnp24Equivalent")
  msg = next((m for m in page.get("messages", []) if m.get("id") == str(message_id)), None)
  if not msg:
    sys.exit(f"No message {message_id} in this chat's last 200; nothing was sent.")
  mri = (msg.get("from") or "").rsplit("/", 1)[-1]
  name = html.escape(msg.get("imdisplayname") or "")
  preview = html.escape(strip_html(msg.get("content")).replace("\n", " "))
  return (f'<blockquote itemscope="" itemtype="http://schema.skype.com/Reply" itemid="{message_id}">'
          f'<strong itemprop="mri" itemid="{mri}">{name}</strong>'
          f'<span itemprop="time" itemid="{message_id}"></span>'
          f'<p itemprop="preview">{preview}</p></blockquote>')


def post(chat_id, text, properties=None, quote=None):
  """Posts a message, under a quote of message `quote` when given; returns its id."""
  if not readable(chat_id):
    sys.exit("Sending to this chat is not supported.")
  encoded = urllib.parse.quote(chat_id, safe="")
  properties = dict(properties or {})
  # clientmessageid lets the server drop a duplicate if a send is retried.
  body = {
    "content": (quoted(chat_id, quote) if quote else "")
               + tag(linkify(bolden(html.escape(text))), properties, chat_id).replace("\n", "<br>"),
    "messagetype": "RichText/Html",
    "contenttype": "text",
    "clientmessageid": str(random.randrange(10**18, 10**19)),
  }
  if properties:
    body["properties"] = properties
  data = msgapi(f"/users/ME/conversations/{encoded}/messages", body)
  return str(data.get("OriginalArrivalTime") or "")


def edit(chat_id, message_id, text):
  """Replaces the text of a message the user sent earlier; Teams marks it Edited. Attachments stay."""
  if not readable(chat_id):
    sys.exit("Editing in this chat is not supported.")
  encoded = urllib.parse.quote(chat_id, safe="")
  properties = {}
  body = {
    "content": tag(linkify(bolden(html.escape(text))), properties, chat_id).replace("\n", "<br>"),
    "messagetype": "RichText/Html",
    "contenttype": "text",
  }
  # A PUT without properties drops the file card, so carry the old one over.
  page = msgapi(f"/users/ME/conversations/{encoded}/messages?pageSize=200&view=msnp24Equivalent")
  old = next((m for m in page.get("messages", []) if m.get("id") == str(message_id)), None)
  if old and old.get("properties", {}).get("files"):
    properties["files"] = old["properties"]["files"]
  # The new text replaces the whole message, so keep a quote box the reply was sent under.
  quote = re.match(r'\s*<blockquote[^>]*schema\.skype\.com/Reply.*?</blockquote>', (old or {}).get("content") or "", re.S)
  if quote:
    body["content"] = quote.group(0) + body["content"]
  if properties:
    body["properties"] = properties
  msgapi(f"/users/ME/conversations/{encoded}/messages/{message_id}", body, method="PUT")
  print(json.dumps({"id": message_id, "chat_id": chat_id, "content": text}))


def delete(chat_id, message_id):
  """Deletes a message the user sent, as the Teams app does: it stays as "This message has been deleted"."""
  if not readable(chat_id):
    sys.exit("Deleting in this chat is not supported.")
  encoded = urllib.parse.quote(chat_id, safe="")
  headers = chat_headers()
  status, data = http(chat_url(f"/users/ME/conversations/{encoded}/messages/{message_id}"),
                      headers=headers, method="DELETE")
  if status >= 400:
    sys.exit(f"Teams call failed: HTTP {status} {json.dumps(data)}")
  print(json.dumps({"deleted": message_id, "chat_id": chat_id}))


def send(chat_id, text, quote=None):
  print(json.dumps({"id": post(chat_id, text, quote=quote), "chat_id": chat_id, "content": text}))


def remember(chat_id):
  """Keeps the last chat sent to, with its account, so a follow-up message goes to the same place."""
  people = load_people()
  name = people["names"].get(people["chats"].get(chat_id))
  if not name:
    headers = chat_headers()
    status, conv = http(chat_url(f"/users/ME/conversations/{urllib.parse.quote(chat_id, safe='')}?view=msnp24Equivalent"),
                        headers=headers)
    name = (conv.get("threadProperties") or {}).get("topic") if status == 200 else None
  DATA.mkdir(parents=True, exist_ok=True)
  LAST_SEND.write_text(json.dumps({"account": ACCOUNT, "chat_id": chat_id, "name": name or "", "sent_at": int(time.time())}))


def last():
  if not LAST_SEND.exists():
    print("{}")
    return
  sent = json.loads(LAST_SEND.read_text())
  sent["minutes_ago"] = int((time.time() - sent.pop("sent_at")) / 60)
  print(json.dumps(sent))


def new_test_chat():
  """Makes a group chat named "test conv" with only the user in it, for trying things out."""
  body = {"members": [{"id": my_id(), "role": "Admin"}],
          "properties": {"threadType": "chat", "fixedRoster": False, "uniquerosterthread": False, "topic": "test conv"}}
  headers = chat_headers() | {"Content-Type": "application/json"}
  request = urllib.request.Request(chat_url("/threads"), json.dumps(body).encode(), headers, method="POST")
  try:
    with urllib.request.urlopen(request, timeout=40) as response:
      # The new chat's id is only in the Location header: .../threads/<id>
      print(json.dumps({"name": "test conv", "id": response.headers["Location"].rsplit("/", 1)[-1]}))
  except urllib.error.HTTPError as error:
    sys.exit(f"Could not make the test chat (HTTP {error.code}).")


def new_group(name, member_ids):
  """Makes a named group chat with the user as admin and the given member ids (8:... form)."""
  members = [{"id": my_id(), "role": "Admin"}] + [{"id": m, "role": "User"} for m in member_ids if m != my_id()]
  body = {"members": members,
          "properties": {"threadType": "chat", "fixedRoster": False, "uniquerosterthread": False, "topic": name}}
  headers = chat_headers() | {"Content-Type": "application/json"}
  request = urllib.request.Request(chat_url("/threads"), json.dumps(body).encode(), headers, method="POST")
  try:
    with urllib.request.urlopen(request, timeout=40) as response:
      print(json.dumps({"name": name, "id": response.headers["Location"].rsplit("/", 1)[-1], "members": len(members)}))
  except urllib.error.HTTPError as error:
    sys.exit(f"Could not make the group (HTTP {error.code}): {error.read().decode()[:300]}")


def onedrive(method, path, data, token, timeout=40):
  auth = f"Bearer {token}" if WORK else f"WLID1.1 t={token}"
  status, body = http(ONEDRIVE + path, data, {"Authorization": auth}, method=method, timeout=timeout)
  if status >= 400:
    error = body.get("error")
    message = error.get("message") if isinstance(error, dict) else body.get("message")
    sys.exit(f"OneDrive call failed: {message or f'HTTP {status}'}")
  return body


def send_file(chat_id, path, text=""):
  """Uploads to the user's OneDrive and posts it as a file card, the way the Teams app does."""
  if not readable(chat_id):
    sys.exit("Sending to this chat is not supported.")
  file = Path(path).expanduser()
  if not file.is_file():
    sys.exit(f"No such file: {path}")
  if file.stat().st_size > MAX_FILE_MB * 2**20:
    sys.exit(f"File is over {MAX_FILE_MB} MB.")
  token = onedrive_token()
  # A name already taken in the folder gets " 1" added, as in the Teams app.
  where = urllib.parse.quote(f"{CHAT_FILES}/{file.name}")
  rename = "@microsoft.graph.conflictBehavior" if WORK else "@name.conflictBehavior"
  item = onedrive("PUT", f"/drive/root:/{where}:/content?{rename}=rename", file.read_bytes(), token, 600)
  if WORK:
    # A view-only link only the chat's members can open, signed in.
    members = [{"objectId": m.removeprefix("8:orgid:")} for m in other_members(chat_id, my_id()) if m.startswith("8:orgid:")]
    link = onedrive("POST", f"/drive/items/{item['id']}/createLink",
                    {"type": "view", "scope": "users", "recipients": members, "sendNotification": False}, token)
    site, url = item["webUrl"].split("/Documents/")[0] + "/", item["webUrl"]
  else:
    # A view-only link that opens without sign-in (the Teams app makes an edit link).
    link = onedrive("POST", f"/drive/items/{item['id']}/action.createLink", {"type": "view", "scope": "anonymous"}, token)
    site = f"{PERSONAL_CONTENT}/{item['parentReference']['driveId']}"
    url = f"{site}/Documents/{CHAT_FILES}/{item['name']}"
  name, share = item["name"], link["link"]["webUrl"]
  unique_id = re.search(r"\{([0-9A-Fa-f-]{36})\}", item["eTag"]).group(1).lower()
  ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
  card = {"@type": "http://schema.skype.com/File", "version": 2, "id": unique_id, "itemid": unique_id,
          "fileName": name, "fileType": ext, "type": ext, "title": name, "state": "active",
          "baseUrl": site, "objectUrl": url,
          "fileInfo": {"itemId": None if WORK else item["id"], "fileUrl": url, "siteUrl": site, "serverRelativeUrl": "",
                       "shareUrl": share, "shareId": link.get("shareId") or link["id"]},
          "fileChicletState": {"serviceName": "p2p", "state": "active"}, "providerData": "",
          "botFileProperties": {}, "permissionScope": "users" if WORK else None,
          "filePreview": {"previewUrl": "", "previewHeight": 0, "previewWidth": 0}}
  message_id = post(chat_id, text, {"files": json.dumps([card])})
  print(json.dumps({"id": message_id, "chat_id": chat_id, "file": name, "url": share, "content": text}))


if __name__ == "__main__":
  cmd, args = sys.argv[1:2], sys.argv[2:]
  if cmd == ["login"] and len(args) <= 1:
    login(*args)
  elif cmd == ["login-browser"]:
    browser_login()
  elif cmd == ["renew"]:
    renew()
  elif cmd == ["status"]:
    show_status()
  elif cmd == ["find"] and args:
    find(" ".join(args))
  elif cmd == ["history"] and args:
    limit = 20
    if "--limit" in args:
      at = args.index("--limit")
      limit = int(args[at + 1])
      del args[at:at + 2]
    if len(args) != 1:
      sys.exit(__doc__)
    if not readable(args[0]):
      sys.exit("This chat cannot be read here. The self-chat (48:notes) still fails.")
    print(json.dumps(messages(args[0], limit)))
  elif cmd == ["edit"] and len(args) == 3:
    edit(*args)
  elif cmd == ["delete"] and len(args) == 2:
    delete(*args)
  elif cmd == ["send"] and (len(args) == 2 or (len(args) == 4 and args[2] == "--quote")):
    send(args[0], args[1], args[3] if len(args) == 4 else None)
    remember(args[0])
  elif cmd == ["send-file"] and len(args) in (2, 4) and (len(args) == 2 or args[2] == "--text"):
    send_file(args[0], args[1], args[3] if len(args) == 4 else "")
    remember(args[0])
  elif cmd == ["last"]:
    last()
  elif cmd == ["index"]:
    index()
  elif cmd == ["new-group"] and len(args) >= 2:
    new_group(args[0], args[1:])
  elif cmd == ["new-test-chat"]:
    new_test_chat()
  elif cmd == ["watch"]:
    import live_watch
    options = {"--every": "20", "--since": None}
    for name in options:
      if name in args:
        at = args.index(name)
        options[name] = args[at + 1]
        del args[at:at + 2]
    flags = {name: name in args for name in ("--once", "--mine")}
    chats = [a for a in args if a not in flags]
    if any(a.startswith("--") for a in chats):
      sys.exit(__doc__)
    live_watch.run(sys.modules[__name__], chats, max(10, int(options["--every"])), flags["--once"], options["--since"], flags["--mine"])
  else:
    sys.exit(__doc__)
