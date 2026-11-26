# Watch for incoming messages

Only when the user asks to watch Teams, or to watch named chats or people. Never start a watch on your own, and stop it when they say stop.

## Start

1. Pick the chats. If the user named people or groups, then `find` each one and pass their chat ids. If they said "all of Teams", then pass no ids.
2. Start it with the Monitor tool (not Bash):
   `python3 -u ${SKILL_DIR}/scripts/teams_chats.py watch [chat-id...] [--every N] 2>&1`
   Add `--work` for the work account. Set the Monitor timeout to its maximum.
3. When the Monitor expires, start it again, for as long as the user still wants the watch. When they say stop, stop it with TaskStop.

Done when the Monitor is running and you have told the user which chats it watches.

The script checks the recent-chats list every 20 seconds (`--every`, at least 10). It uses no AI. You only wake when it prints a line. Its first check only records where each chat is, so older messages never print. Only messages from other people print, never the user's own.

## Each message

Each event is one JSON line: `chat_id`, `chat` (name), `author`, `content`, `timestamp`.

1. Read the chat around it: `history <chat-id> --limit 10`.
2. Work out what the person wants. Do the reading work it needs (look up a PR, a PM ticket, code, a log).
3. Tell the user, in a few lines, who wrote, what they want, what you found, and a suggested reply in their voice.

Done when the user has that summary. Every send still waits for their OK. You reply on your own only when they give a standing OK for one named chat; then follow [live-conversation.md](live-conversation.md).

A `check_failed` line means a check did not go through. If it repeats, then run `status`. If the user is signed out, then tell them.

## Limits

- It is not instant. A message shows up within about 20 seconds.
- It sees the 50 most recently active chats. A new message moves its chat into that list.
- Teams' old push service for new messages is switched off (it answers HTTP 410). The newer one is private, so this check is the reliable route.
