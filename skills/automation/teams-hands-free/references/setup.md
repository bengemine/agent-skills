# Setup and per-user files

The skill folder holds only instructions and scripts. Everything about one person lives under their home, in the files below. Each file is made by a setup step or by the scripts themselves. Add `--work` to a command to run it on the work account.

| File | What it holds | How it is made |
|---|---|---|
| `~/.config/teams-hands-free/config.json` (mode 600) | Settings: `email`, `draft_with`, `phrasings`, `test_chat`; under `work`: `email`, `name`, `test_chat`, `who` (a plain-English rule naming who belongs on the work account, or a file that says so) | Steps 1 and 3 |
| `~/.config/teams-hands-free/credentials.json`, work: `work-credentials.json` | Login. Never print them. | Step 2 |
| `~/.local/share/teams-hands-free/people.json`, work: `work-people.json` | People index (below) | Step 4, then `find` |
| `~/.local/share/teams-hands-free/last-send.json` | Last chat sent to, on either account (`teams_chats.py last`) | Each send |
| `~/.local/share/teams-hands-free/converse-*.json` | Last message handled in a live conversation | `converse.py` |
| `~/.local/share/teams-hands-free/chrome-profile/` (mode 700) | Personal only: a browser profile holding a live Microsoft sign-in. Keep it private. | Step 2 |
| `~/teams-keepalive.log` | Output of the scheduled `renew` | Step 5 |

## Setup steps

Run once per person, and again for any account they add later. Skip a step whose result already exists.

0. **Tools (personal account only).** The personal sign-in drives a browser, so check all three:
   - Node: `node --version` prints a version. If it is not on the PATH, then the script also finds `~/.nvm/versions/node/*/bin/node`. If missing, then install Node (for example with nvm).
   - Playwright: `npm ls -g @playwright/test` lists it. If missing, then run `npm install -g @playwright/test`. The script loads it from that Node's global modules.
   - Chrome: `google-chrome --version` prints a version. If Chrome is missing, then the script uses Playwright's own Chromium instead; install that with `npx playwright install chromium`.

   Done when Node and Playwright are found and Chrome or Playwright's Chromium is installed. If they cannot be installed, then use the manual `teams_chats.py login` instead and expect to sign in by hand about once a day.
1. **Settings.** If `config.json` is missing, then create it with mode 600. Ask the user for each value:
   - `email`: their personal Microsoft account.
   - `draft_with`: how to write messages for them. This is a writing-voice skill to load, or `plain`.
   - `phrasings`: start as `{}`. It fills as they correct drafts.
   - `work`: only if they also use a work (organization) Teams account. It holds `email`, and `name`: what they call that account, usually the company name.

   Done when every account they use has its `email`, and `draft_with` and `phrasings` exist.
2. **Sign in.** Follow SKILL.md step 2 for each account. For a new personal account that means `teams_chats.py login-browser`, then `chmod 700 ~/.local/share/teams-hands-free/chrome-profile`. Some organizations block the work account's code sign-in. If the approval page shows an error, then tell the user the work account cannot be used, and remove `work` from the settings. Done when `teams_chats.py status` prints `"signed_in": true`.
3. **Test chat.** Run `teams_chats.py new-test-chat`. It makes a group named "test conv" with only the user in it. Save its output (`name`, `id`) as `test_chat`, or `work.test_chat` for the work account. Done when that setting holds the chat's name and id.
4. **People index.** Run `teams_chats.py index` in the background, and tell the user it takes minutes. Done when the account's index file exists.
5. **Schedule (personal account only).** Add this line with `crontab -e`, using the real path of this skill's `scripts/teams_chats.py`:

   ```
   0 */2 * * * { date -Is; /usr/bin/python3 ~/.claude/skills/teams-hands-free/scripts/teams_chats.py renew; } >> ~/teams-keepalive.log 2>&1
   ```

   Done when `crontab -l` shows it and `teams_chats.py renew` prints `"signed_in": true`.

Setup is done when every account the user uses has passed its steps (the work account skips 0 and 5).

## People index

Teams' chat list gives no name for a 1:1 chat or an untitled group. So each account keeps a local index of who each 1:1 chat is with, who is in each untitled group, and everyone's name. `find` cannot name a chat without it.

- Build or rebuild: `teams_chats.py index`, in the background. It reads every chat once and takes names from messages and "added to chat" notices. Work takes about 3 minutes, personal about 25. It prints how many people still have no name.
- Kept current: every `find` adds chats that are new since the last run. A new person gets a name only from messages in their own chat; anyone else waits for the next rebuild.
- Rebuild when `find` reports unnamed chats, or when a group's members look out of date.
- Deleting an index file changes nothing in Teams; a rebuild restores it.

## Personal sign-in lifetime

The personal account signs in as the Teams web app. Microsoft gives that kind of sign-in a fixed 24 hours, and using it does not extend that. So renewing only the 6-hour chat pass (what `status` does) still loses the sign-in every day.

The kept browser profile is what lasts: one sign-in there with "Stay signed in" stores Microsoft's own session, which keeps renewing. `renew` uses it:

- If the stored sign-in is under 20 hours old (`AUTH_MAX_AGE`), then it only renews the chat pass, like `status`. So running it every 2 hours costs nothing.
- If it is older, or Microsoft rejects it, then it opens the profile headless at the sign-in page, gets a new code with no password, and stores a new 24-hour sign-in.
- If the profile's own Microsoft session has ended, then it prints `needs_login`, and the log shows it. Run `login-browser` once more.
- If the laptop sleeps past 24 hours, then the next run still recovers through the profile.

The work account is unchanged: device code sign-in, lasting 90 days. `renew` does nothing for it.
