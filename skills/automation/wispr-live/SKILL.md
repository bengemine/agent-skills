---
name: wispr-live
description: Follow a Wispr Flow meeting while it is still running — silent by default, live updates only when asked, at the interval the user picks; on request, answers the meeting's questions in a chat from the cases.
disable-model-invocation: true
---

# Wispr live

The Wispr Flow tools only see a meeting after it ends. While it runs, Wispr Flow writes the transcript to disk every few seconds, and `scripts/wispr_live.py` (below, `wispr_live.py`) reads it from there. For a meeting that has ended, use the Wispr Flow tools instead.

The skill only reads, apart from joining a call when asked. Never write to, move or delete anything in the Wispr Flow folder, and never start, stop or change a recording.

## Silent mode (the default)

1. Run `wispr_live.py find`. Done when you've told the user in one line which meeting you're on (platform and start time), or that no meeting is live. For a Teams meeting, add that you can also watch the shared screen if they ask.
2. Stay silent about the meeting until the user asks something. To answer, read the lines that fit the question, then reply from them:
   - `read --last 40` for what is being said now
   - `read --new` for what changed since you last looked
   - `read` for the whole meeting so far

## Live mode (only when the user asks for updates)

Start a Monitor running `wispr_live.py watch --every <seconds> --to <scratchpad>/wispr-live`, with `timeout_ms` 1800000. Use the interval the user names. If they name none, use the default of 30 seconds, so the user's screen gets few notices. Wispr Flow writes text a few seconds after people speak, so going below 3 seconds gains little.

- **Never print transcript text to the terminal.** Malayalam and other non-Latin text garbles Claude Code's screen, and the damage stays in the terminal history. With `--to`, each event is one English notice naming a file; Read that file. In silent mode, write `read` output to a file and Read it too.
- **Each event** is a batch of new lines. Reply only when it matters: the team gets a fact wrong, asks something the sources answer, or hits a real gap. Otherwise reply in one short line. When the user wants you to take part in the meeting, start each reply with a **Context:** line (what the team is on, who is speaking) and then **Say:**, the words the user can speak, in first person, with the source for each fact.
- **To change the interval**, stop the Monitor with TaskStop. Then start it again with the new `--every`.
- **To stop updates**, stop the Monitor and go back to silent mode.
- **When the Monitor expires** (30 minutes), start it again with `--catch-up` so no lines are lost.
- **On `MEETING_ENDED`**, run `find`. If the same meeting is still live (the user left and rejoined), start the Monitor again with `--catch-up`. If a new meeting started (for example after Teams' 60-minute limit), tell the user, and follow it only if they ask.

## Chat answers (only when the user asks)

If the user asks you to answer the meeting's questions in a chat (group or one-on-one) from the cases being discussed, read [references/chat-answers.md](references/chat-answers.md) first and follow it. It runs on top of Live mode. Read it too when the user asks to add a meeting to a questions list or page.

## Join a call (only when the user explicitly asks you to join)

Read [references/join-call.md](references/join-call.md) and follow it. If the user did not ask you to join, then do not read it.

## Screen mode (Teams only, only when the user asks)

`scripts/teams_screen.py` (below, `teams_screen.py`) takes pictures of the Teams meeting window, so you can see what someone is sharing. The pictures show the user's screen, so never start it on your own, not even when a screen share seems to be going on.

- **To start**, run `teams_screen.py watch` in the background (Bash `run_in_background`). One PowerShell sends a picture every half second, and the last 30 seconds stay in memory. It saves a picture when the shared screen changes and settles (`screen`), every few seconds while it keeps moving (`moving`), and for **every** transcript line the picture from when its words started (`said`), so the cursor shows what the speaker meant. A line on an unchanged screen, cursor included, reuses the last picture. There is no word list: deciding which lines are about the screen is your job at wrap-up, from the text. Each meeting gets its own folder, with `timeline.tsv` listing every picture, the reason, and the words for `said` rows. It costs about 1% of the computer's CPU.
- **To answer** a question about the screen, run `teams_screen.py latest --n 1` (more for "what did they show earlier"), Read that picture, and pair it with the transcript lines from the same time. Look at pictures only to answer.
- **`MINIMIZED`** means the user minimized Teams. Tell them: Windows stops drawing a minimized window, so nothing can be captured; Teams behind other windows works. **`NO_WINDOW`** means no meeting window is open.
- **To stop**, TaskStop the background command. It also stops by itself on `MEETING_ENDED`; then do the wrap-up below.

### Wrap-up: screen notes, then delete the pictures

Do this without being asked when the `watch` command exits with `MEETING_ENDED` (its background task finishing tells you), or when the user asks. If a session ends first, the pictures stay: when `find` runs later and an older meeting still has a picture folder, tell the user and offer this wrap-up for it.

1. Run `teams_screen.py digest --meeting <id>`. With no tokens spent, it groups near-identical pictures into screens, prints one line per screen group (time range and best picture), makes contact sheets (9 screens per image), and writes `_working-files/said.tsv`: every spoken line with its screen group, picture and a crop around what changed (mostly the cursor). Then:
   - Read the contact sheets to see the whole meeting.
   - Read `said.tsv` as text and pick the lines that refer to something on screen, whatever the wording ("this", "the second row", "that button", a Malayalam phrase, a garbled line whose neighbours make it clear).
   - Read the crop (or the picture, when there is no crop) only for those lines, and the best picture of a group only where you need its details. Never Read every picture.

   Write `screen-notes.md`: a timeline of what was shown. Each entry covers one screen group: its time range, what was on screen (which page, ticket, document or section; key text, numbers or decisions visible), and for each line about the screen, what it referred to, with the words. Do not summarize the talk itself; Wispr Flow does that. Done when every screen group has an entry.
2. Save it in `<notes folder>/<YYYY-MM-DD> <meeting title> [<meeting id>]/`, where `<notes folder>` is where the user keeps meeting notes (ask once). The meeting id is the same one the Wispr Flow tools use, so when the user says "also check the screen notes" for a meeting found with those tools, look for the folder with that id. Copy into its `pictures/` subfolder only the pictures the notes link to: the best picture of each screen group, and the picture or crop of each line about the screen. Give the user the link.
3. Check that every picture file the notes name exists in `pictures/`. Only then run `teams_screen.py clear --meeting <id>`, which deletes that meeting's picture folder. Done when the folder is gone and the user has the link to the notes.

**On request only: combine with the Wispr Flow summary.** Get the meeting's summary with the Wispr Flow tools (`get_meeting`; they are read-only, so nothing is written into Wispr Flow). Write `combined.md` in the same notes folder: each summary point with the screen notes and pictures from the same time placed beside it.

## Reading the lines

Each line looks like `[2:41:52 PM IST · 22:48] Them1: ...`, which is the clock time, the meeting time and the speaker.

- `Me` is the user's microphone. Other voices show the name Wispr Flow took from Teams' speaking indicator. When it has none, they show as `Them1`, `Them2`, a voice number. Both are guesses.
- Lines where the user's microphone picked up the other side are dropped as echo.
- Wispr Flow gets names and Malayalam words wrong often. Say so when a name or term in your summary is a guess.
