# WP3 spec: who owes the next email (follow-ups and backfill), template 1.4.0

Rule: code decides who owes a reply. No AI is involved, and the backfill costs no AI credits.

## The rule (rules.py, section 10)
Each message moves a conversation's follow-up state one step (`followup_step`):

| Message | Closes | Opens (unless the exceptions below apply) |
|---|---|---|
| They wrote | "Get a reply from …" (any answer counts, even from a colleague of theirs) | "Reply to <sender>: <subject>". Owner: us. Issue: Waiting on Internal |
| I wrote | "Reply to …" | "Get a reply from <first To address that is not me>: <subject>". Owner: them. Issue: Waiting on Customer |

A sign-off from them, such as "Thanks!", also sets the issue to **In Progress**, because nobody owes a reply. Resolved and Closed are never changed (`rules.signoff_status`).

A message opens nothing when any of these is true:
- **Sign-off.** The new text is at most 200 characters, has no "?" and no request words (please, can you, send, confirm, by, …), and its first line is made only of thanks-words such as "Thanks so much!". Empty text is **not** a sign-off, because it may carry an attachment.
- **Not addressed to me.** For incoming mail, I am not on the To line (CC only, or sent to a list).
- **No valid recipient.** For mail I send, it went only to myself or to an ignored address (noreply…).
- **Ignored subject.** The subject matches the ignore list (automatic reply, invitation…).
- **FYI forward.** It is a forward I sent ("Fw:"/"Fwd:"). Switch this off with `await_on_forwards` in vocab.json.

If a task of the same kind is already open, the new message is a nudge: the count goes up and the "since" date stays. A closed task is reopened (a Reopened event), never duplicated.

**Task keys.** Each task is keyed `<IssueKey>|follow up: reply` or `<IssueKey>|follow up: await`. These keys contain spaces, which AI task keys never do, so the two kinds can never collide.

**Backfill shortcut.** `followup_final` reads only the trailing run of messages from the last speaker's side, because the first message of that run closes the other side's task. Tests show it equals replaying every message on 3,000 random conversations, so the backfill can use it in a few steps with no loop.

## Where it runs
- **Flow 1 (incoming)**, after the issue is written: it reads Graph `uniqueBody` (the new text only) and runs the rule.
- **Flow 4 (sent email, new):** watches Sent Items.
  1. Logs the email: Email Log outcome `Sent`, so every event cites a logged email.
  2. Finds the issue by conversation, or by thread key plus recipient.
  3. Closes "Reply to".
  4. If the rule says so, opens "Get a reply from …", creating the issue first if there is none.
- **Flow 5 (backfill, new):** runs every `backfill_every_hours` (3) until done.
  - **Coverage:** it walks every message from the last `backfill_window_days` (365), newest first, one Graph page per run. Each run handles at most `backfill_per_run` (25) conversations.
  - **Claims:** each conversation is claimed in the Email Log as `backfill:<conversationId>`, so nothing is evaluated twice.
  - **Skips:** conversations that already have an issue are skipped (live flows own them). So are drafts, Deleted Items and Junk.
  - **Open loops:** a conversation where someone is owed a reply gets an issue (Origin `backfill`, EmailCount 0) and one follow-up task. Conversations with no open loop are logged as "No open loop" and get no issue.
  - **State:** progress is kept in the Tracker State list (Cursor, Processed, OpenLoops, Status, LastRunAt). Status becomes `done` when the last page is read.
  - **Errors:** a conversation that fails is logged as Error, and the daily digest lists it. It is not retried automatically.
- **Flow 2 (daily digest)** gains two sections: "You owe a reply" and "Waiting on their reply for 2+ days" (`await_overdue_days`).

## Budget (Power Platform requests, about 6,000 a day on M365 licences)
- A backfilled conversation takes about 15–20 actions, so a run of 25 conversations takes about 450.
- Every 3 hours, that is about 3,600 a day, which leaves room for the live flows.
- About 200 conversations a day means about 5 days for 1,000. Newest come first, so current open loops appear on day one.
- To go faster, raise `backfill_per_run`, or lower `backfill_every_hours` on a Premium licence (40,000 requests a day).

## Checks
- `tests/test_followups.py`: 21 conversations, 12 sign-off texts and 4 quote-stripping texts. It also proves shortcut = replay on 3,000 random conversations. 7 planted bugs, all caught.
- `tests/test_followups_flow.py`: flow 1's and flow 4's expressions are run against the rule on 4,019 texts and 294 sent-email combinations. 8 planted bugs, all caught.
- `tests/test_backfill_flow.py`: flow 5's per-conversation expressions are run against the rule on 2,504 random Graph conversations. 5 planted bugs, all caught.
- Definition gates 10 and 11 apply the flow-1 rules to flows 4 and 5: one run at a time, escaped filters, bounded reads, writes inside Try, runAfter, take(). Gate 12 keeps every expression under 8,192 characters.
- verify.js FU-01: no issue both owes and awaits a reply.
- verify.js FU-02: a follow-up key belongs to its own issue.
- Both have planted controls and fixtures.

## Platform facts used (live probes, 2026-12-09)
- Outlook "Send an HTTP request" accepts `CustomHeader1: Prefer: outlook.body-content-type="text"`, so `uniqueBody` comes back as plain text with no quoted history.
- `GET /me/messages?$filter=conversationId eq '<encoded>'` returns the whole conversation across folders.
- The trigger "When a new email arrives (V3)" accepts `folderPath: SentItems`.

## Limits
- Only the first 5 To addresses of a message are read (`max_recipients`).
- A client who answers from a brand-new email thread with a different subject is not matched. Close the task with `[done TSK-nnnn]`.
- The backfill does not use AI. Backfilled issues are titled by subject, and their summary is the last message's new text.
