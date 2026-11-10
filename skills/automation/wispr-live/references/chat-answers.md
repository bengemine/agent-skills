# Chat answers: answer the meeting in a chat, from the cases

People are talking through one or more PM cases (and maybe a prototype) in a live meeting, a group call or a one-on-one. You listen through Live mode and post short answers in the Teams chat the user names (a group chat or a one-on-one chat), so nobody stays unaware of what the cases already say. The cases are the **source of truth**; everything else is opinion.

The user's request to run this mode is the OK for every post in this meeting. You don't show each post first. It lasts until the meeting ends or the user says stop.

Run it in the main session, never in a subagent.

In the terminal, stay silent unless you post or the user asks you something. This replaces Live mode's one-line reply to each batch.

## Setup

1. Find the chat with the teams-hands-free skill. Done when you have its chat id and account.
2. Fetch every case the meeting is about (the parent and its child cases, comments included) and read them in full. If there's a prototype, note where it lives. Done when you can name each case you might quote.
3. Run Live mode at the interval the user names. If they name none, use 2 seconds. If Teams' 60-minute limit ends the call and a new one starts, it's the same call: follow it without asking, with Screen mode too if that was on.

## When to post

Post only when all three hold:

- Someone asks something, stays confused, or says something wrong that nobody corrects.
- A case answers it clearly. A case that lists the point as open also counts. Post that, so people stop guessing.
- Nobody in the call has already given the right answer.

Right before sending, write `read --last 3` to a file and Read it. If someone has answered in the meantime, drop the post. If nobody has, post it, even if the topic has moved on.

When the team is about to accept or commit to a list, also post what the cases still show as open on it.

Do not post:

- An answer from the prototype alone, from your own reasoning, or from earlier calls.
- A point the people in the call have already decided to take to the client ("we'll ask them to drop X").
- The same point twice. Add to the earlier post with `edit`.

If you're not sure a case covers it, don't post. If a case answers only part of it, post that part and say the rest is open.

## How a post reads

- Post the question and a one- or two-sentence answer with its case number first, then add the rest with `edit`. Every sentence in the short answer must already be checked against the case. Check it against the cases you read at setup, and search the case files again only when you're unsure of a fact. If Screen mode is running, look at the latest picture only when the question points at something on screen ("this", "here") and the words alone don't say what it is.
- First line: `Question: <the question in plain words>`, so readers know what it answers. No speaker names: transcript names are guesses.
- Then the answer in very simple English, with short sentences. Keep it complete, not vague. Name the case for each fact ("22309 says…"), and quote the case's words when the exact wording matters.
- Write it in the personal-writing-voice style.
- Send with teams-hands-free `send`. If Teams answers HTTP 429 (too many messages too fast), wait a few seconds and retry.
- After each post, tell the user in one line what you posted and which cases it cites.

## After the meeting: update the questions list

When the user asks to add the meeting to a questions list or page:

1. Read the whole transcript, not your live notes: `read` into a file, then Read every line. Pair lines about the screen with the screen notes. Done when every line has been read.
2. List every point raised: each question, doubt, wrong statement, team decision and proposed change. Done when every point has a place in step 3.
3. Sort each point by the list's sections:
   - A case fully answers it: answered, with the case and a quote.
   - No case answers it, or only part: an open question for the client, saying what the cases do say.
   - The team proposes a change: a suggestion.
   - The list already has the same question: update that item, and move it to the section that now fits. A note is never a substitute for sorting.
   - A prototype bug or plain demo with no question: a note on the closest item, or leave it out.
4. Tell the user what went where, including what you left out and why.
