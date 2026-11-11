---
name: meeting-live
description: Transcribe a live Teams call on this PC (Malayalam with Koyal, or English) — silent by default, English updates when asked, speakers named by voice.
disable-model-invocation: true
---

# Meeting live

Everything runs on this PC; nothing goes to the cloud. `scripts/meeting_live.sh` (below, `meeting_live.sh`) records what the speakers play, transcribes it in pieces about 10 seconds behind the speech, and names each line's speaker by voice. `/wispr-live` is the cloud alternative.

All the scripts live in this skill; the models, voice profiles and recordings live where `scripts/env.sh` says.

**Never print transcript text to the terminal.** Malayalam garbles Claude Code's screen. `meeting_live.sh` writes text only to files; Read those files. Every reply to the user is in English.

## Start

1. Run `meeting_live.sh check`. On `READY`, go on. On any `MISSING` line (a new computer, or something removed), read [references/setup.md](references/setup.md) and set up only the sections those lines name; ask the user before each install or download, since the models are large and Koyal needs their Hugging Face sign-in. `English only` lines matter only for an English meeting. Done when `check` prints `READY`.
2. Run `meeting_live.sh start [ml|en] [seconds]`. Malayalam (`ml`, Koyal) is the default and also handles Manglish; use `en` only when the user says the meeting is in English. Use 15-second pieces unless the user names another length (10 is faster, 30 is more accurate). Done when it prints `STARTED` and you have told the user, in one line, the language and the piece length.
3. Stay silent about the meeting until the user asks something. To answer, run `meeting_live.sh lines --last 40 --to <scratchpad>/meeting-live/now.txt` (drop `--last` for the whole meeting so far), Read the file, and reply from it.

## Live updates (only when the user asks)

Start a Monitor running `meeting_live.sh watch --to <scratchpad>/meeting-live --every 5`, with `timeout_ms` 1800000. Each event names a batch file: Read it and reply in plain English with what was said, who said it, and any decision, deadline or question aimed at the user. Use the interval the user names, if any.

- The transcript has slips, mostly English words in Malayalam letters ("rickshaw" for "rituals", "free" for "freeze"). Read through them from context and state your reading as fact, with no "likely", "probably" or "may": the user trusts it. Flag only a line you cannot make sense of at all.
- **When the Monitor expires**, start it again with the same command; it resumes where it stopped.
- **To stop updates**, stop the Monitor (TaskStop) and go back to silent.
- **On `MEETING_ENDED`** (the Teams meeting window closed for 90 seconds, or 3 minutes with no call sound), do Stop below. Leaving and rejoining Teams within 90 seconds does not end it.

## Speaker names

A line starts with a saved person's name, `New voice N` for a voice with no profile yet, or no name when it is too short to match. When it becomes clear who a new voice is (someone calls them by name and that voice answers), tell the user who you think it is. Once the user confirms, or names the person themselves, run `meeting_live.sh name "New voice N" "Full Name"`. Names apply from the next piece on, and in every later meeting.

The voice profiles in `$KOYAL_ROOT/voices` (see `scripts/env.sh`) are personal data about colleagues. They stay on this PC.

## Stop

When the user says the call is over, or on `MEETING_ENDED`: stop the Monitor, then run `meeting_live.sh stop`. Done when it prints `STOPPED` and you have given the user the transcript link. Stop deletes the audio and keeps `transcript.txt`.

To change the language or piece length mid-call, run `stop`, then `start` with the new values. A few seconds of audio are lost, and the new part gets its own transcript.

`meeting_live.sh status` shows what is running, for when something looks stuck.
