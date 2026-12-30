---
name: teams-hands-free
description: Microsoft Teams chat from the terminal — message, send a file to, ping, tell, reply to, check what someone said, or watch for new messages, in a 1:1 or group chat, as the user on their personal Teams account (default) or their work Teams. Use whenever the user mentions Teams or asks to message a colleague or group there.
---

# Teams hands-free

Acts as the user on Microsoft Teams, on one of two accounts: **personal** (teams.live.com, the default) or **work** (the user's organization account). `--work` anywhere in a `teams_chats.py` or `converse.py` command runs that one command on the work account.

> **Warning: unofficial, use at your own risk.** This skill calls Microsoft's private Teams and OneDrive endpoints and signs in as Microsoft's own Teams apps. Microsoft does not document or support this. It may break at any time, and it may conflict with Microsoft's terms of use. Use it only with your own accounts. On a work account, the organization's IT rules also apply. Tell the user this once before the first sign-in on each account.

Everything runs through one Python script, `${SKILL_DIR}/scripts/teams_chats.py` (below, `teams_chats.py`; `SKILL_DIR` is the folder holding this file). Nothing personal lives in this folder. The settings used below (`draft_with`, `phrasings`, `test_chat`, `work.name`, `work.who`) are in `~/.config/teams-hands-free/config.json`. [references/setup.md](references/setup.md) lists every per-user file and how each is made.

**First use, or a new account:** if `config.json` is missing, a command says a setting is missing, the account has no people index file, or the user adds an account, then follow [references/setup.md](references/setup.md) for that account first.

**Reads are free. Every send waits for the user's OK, always.** The word "send" alone is not an OK, and neither is dictating the words. Show the account, recipient, exact text and any file first. The one exception: the user says in the same request to send it without asking for approval (for example "send it off without asking me"). Then send at once and show the sent text. Before any draft or send, take a quick look at the chat (step 4, **Before you write**). Anything you write for them: draft it the way `draft_with` in their settings says, starting from their usual wording in `phrasings` when the situation matches (a common way they say it, not a fixed template), then show the account, recipient, exact text and any file, and wait. When they correct a draft to their usual wording for a recurring situation, offer to add it to `phrasings`. One OK covers one message.

## 1. Account

Each person belongs to one account. Pick it fresh for every message, by who the message goes to, never by which account the last message used.

1. If the user names an account (work or office Teams, "the other Teams", the `work.name` in settings, or personal), then use it.
2. If the reply answers a message someone sent, then use the account that message came in on.
3. Otherwise look the person up as `work.who` in settings says. If they belong on work, then use `--work`; otherwise use personal. Names may differ in spacing or punctuation (`Jane AB` is `Jane A B`). For a group, use the account the group is on.
4. If `work.who` does not place the person, then use personal, and say so in the draft.
5. If `find` finds nobody on the chosen account, then run the same `find` on the other account. If the person is there, then offer that account in the draft.

The test chat (`test_chat`, `work.test_chat`) is on both accounts; test on the account the real message will use. Done when you know the account for this one message.

## 2. Session

Run `teams_chats.py status` on the chosen account. Done when it prints `"signed_in": true`. It renews the session on its own from the stored refresh token.

If it says to sign in:
- **Work account:** run `teams_chats.py --work login` in the background. Its first output line has `open` (a link), `code` and `account`. Give the user the link and code and ask them to approve while signed in as that account. The command finishes by itself and prints `signed in`.
- **Personal account:** first run `teams_chats.py renew`. While the kept browser profile is still signed in to Microsoft, it signs in again silently and prints `signed in` or `"signed_in": true`. Only if it prints `needs_login`, run `teams_chats.py login-browser`: one Chrome window opens at the Microsoft page. Ask the user to sign in as the configured email and click **Yes** on "Stay signed in". It captures the code itself and prints `signed in`. If the browser cannot run, then use `teams_chats.py login`; its output says what to do.

## 3. Find the chat

`teams_chats.py find <name>` searches named groups (live from Teams), people (1:1 chats) and untitled groups (type `untitled group`, named by their members, as Teams shows them); every word must appear; newest first. Done when you have one chat.

- Several matches → take the top one only when it is clearly the person or group named and the rest are other people or older chats; otherwise ask.
- If the result carries a `note` about unnamed chats, or the user says someone is missing, then rebuild the people index (see [references/setup.md](references/setup.md)) and `find` again. If they are still unnamed, then tell the user; don't guess another chat.
- Someone with no known name shows by the readable part of their id (`jane.doe_7`), with `name_from_id: true`. If you pick one, then tell the user it was matched by id.
- "Unknown User" chats are out of scope.

## 4. Read or send

- Read: `teams_chats.py history <chat-id> --limit <n>`. Each message has `from` (sender id); the user's own sent through this script have an empty `author`. A message with attachments has `files` (name, link).
- **Before you write** or send, take one quick look at the chat: one `history <chat-id> --limit 20` call, a fast read of all sides (the user, the others, anything an agent sent), then write. No other lookups, and no summary of the chat for the user. The point is to not repeat what was already said, and to fit the message to where the chat stands. If the user already answered the point, then tell them in one line instead of sending. If it answers one particular message, then use `--quote`. Keep the other person's words for things.
- Send: `teams_chats.py send <chat-id> "<text>"`, then read the last two messages back to confirm it landed. Newlines become line breaks, URLs become clickable links, `[text](url)` shows the text as the link, and `**text**` becomes bold. Bold is for the one line the reader must not miss (a caution, a deadline), never decoration. No other formatting. `@[Full Name]` becomes a real mention that shows only the first name; the full name must match the people index exactly, or nothing is sent. Whenever a message names someone, tag them there: `@[Jane Doe] can you check this?`. In a group, `@[Everyone]` is the Everyone mention that notifies every member; use it wherever the message addresses the whole group (`Hi @[Everyone],`), never plain "everyone".
- Quoted reply: add `--quote <message-id>` to `send` (a message id from `history` in the same chat) to answer that message under a quote of it, as the Teams Reply button does. Use it when the user says to reply to or quote a particular message.
- Edit: `teams_chats.py edit <chat-id> <message-id> "<text>"` replaces the text of a message the user already sent (the `id` the send printed, or the message id from `history`). Teams marks it Edited; a file card on it stays. Use it to fix or add to a sent message instead of posting it again.
- Delete: `teams_chats.py delete <chat-id> <message-id>` deletes a message the user sent (only their own). Teams shows "This message has been deleted"; in `history` it stays with empty text.
- New group: `teams_chats.py new-group "<name>" <member-id>...` makes a named group chat with the user as admin. Member ids are the `8:...` ids from the people index (`~/.local/share/teams-hands-free/people.json`, `names`). The group is a real chat from the moment it exists, so confirm the name and member list with the user first.
- Send a file: `teams_chats.py send-file <chat-id> <path> [--text "<text>"]`, confirmed the same way. Any file type up to 100 MB; it shows as a file card, images too. Like the Teams app, it stores the file in the user's OneDrive (`Microsoft Teams Chat Files`; deleting the message leaves it there) and links it view-only. On personal, anyone who has the link can open and download it without signing in. On work, only the chat's members can, signed in; someone added to the chat later cannot.
- Test: to try anything new or changed (a script fix, a new message format, an edit), use the `test_chat` from settings (`work.test_chat` on the work account), never a real person's or team's chat. Test messages there need no OK. Test the text only; files go to the real chat once the text is approved.

## 5. Who is in a meeting

To get the real name of everyone in the open Teams desktop meeting, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w ${SKILL_DIR}/scripts/meeting_roster.ps1)"`. It opens the People panel for a few seconds, prints one name per line and closes the panel. Done when it prints names, or `NO_MEETING` when no meeting window is open. Before you name anyone from a meeting transcript, match the heard name to this list; if it matches nobody, then don't use that name.

To hold a live back-and-forth conversation with someone (keep replying until they wrap up), read [references/live-conversation.md](references/live-conversation.md) first.

Only when the user asks you to watch all of Teams or certain chats and act when a message comes, read [references/watch.md](references/watch.md) first. Waiting uses no AI.

## Limits

- Works for Teams-native chats (`@thread.v2`, work 1:1 `@unq.gbl.spaces`) and old Skype-style ones (`@thread.skype`, `@p2p.thread.skype`); the script sends the header the Skype-style ones need (`ms-ic3-additional-product: Sfl`; without it the server answers `Invalid ThreadId`).
- It cannot start a chat with someone the user has never chatted with — they start it in the Teams app, then the skill finds it. The personal self-chat (`48:notes`) fails with `LocationLookupFailed`.
- No search inside messages. No work channels (`@thread.tacv2`).
- This uses Microsoft's private chat and OneDrive services, signing in as the Teams web app (work: the Teams desktop app). It can break without notice.
