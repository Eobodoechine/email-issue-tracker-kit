# WP1 spec: P0 fixes and the offline golden harness

Source of truth for the plan: /home/claude/books/SYNTHESIS.md (section 1 defects D1-D15, section 4 WP1).
Shared vocabulary: vocab.json. Owner's rule: code decides, AI only proposes.

## File ownership
Parallel builders must not touch each other's files.

| Owner | Files |
|---|---|
| lead (main session) | vocab.json, WP1_SPEC.md, build_flows.py, provision-sharepoint-lists.js, config.json, release.py, golden_check.py |
| expr-eval builder | expr_eval.py, tests/test_expr_eval.py |
| verify builder | make_verify.py, tests/verify_fixtures/*, tests/run_verify_tests.js |
| definitions-gate builder | check_definitions.py, tests/test_check_definitions.py, tests/bad_defs/* |
| rules + golden builder | rules.py, golden/*.json, golden_lint.py, tests/test_rules.py |

## Reference semantics (rules.py must implement exactly this; the flows implement the same)

**Inputs per email:** id, conversationId, subject, from, received (ISO UTC), body (string; may be HTML), plus the existing-issue row (or none) and the stored or new AI proposal.

### 1. Tag parse (fixes D7)
- If the subject contains `[ISS-`, take the text after the LAST `[ISS-` up to the next `]`.
- Accept it only if it is 1-6 characters and every character is a digit 0-9. Otherwise the result is `NONE`.
- The issue key looked up is `ISS-` + the digits exactly as written. `[ISS-0003]` gives `ISS-0003`; `[ISS-3]` gives `ISS-3`, which won't match `ISS-0003`. That is acceptable and documented.

### 2. Commands
- Lowercase the subject. Detection order is first match: `[done tsk-` gives kind done; else `[resolve iss-` gives resolve; else `[close iss-` gives close; else none.
- The number is the text after the LAST occurrence of that token up to the next `]`, with single quotes removed.
- **Allowed:** lowercased From is exactly one of config `command_senders`.
- A command runs only if kind is not none AND allowed.

### 3. Routing order
1. **Claim** (D1/D5). Insert the log row with Outcome InProgress.
   - If a row exists with a FINAL outcome, stop (duplicate).
   - If it exists with InProgress or Error and Attempts >= max_attempts, set Outcome Failed and stop.
   - Otherwise increment Attempts and continue.
2. **Command:** if it runs, the outcome is Command.
3. **Find issue:** ConversationId equal, OR IssueKey equal `ISS-<tag>` when the tag is not NONE.
3b. **Thread fallback (v1.2.0, live finding 2026-12-09):** only when step 3 found nothing AND the thread key is not empty,
   look for an issue with the same ThreadKey, the same RequesterEmail, Status not Resolved/Closed, LastActivity within
   `thread_match_max_age_days`; newest first. A match is "matched_by = thread" and the note says so.
   - Thread key = lower-cased trimmed subject; first `[iss-...]` tag removed; up to `thread_prefix_passes` leading
     `re:` / `fwd:` / `fw:` removed (one per pass, re-trimmed); double spaces collapsed (3 passes);
     empty if shorter than `thread_key_min_chars`; cut to `thread_key_max_chars`.
   - Why: a Gmail reply arrived in Outlook with a NEW conversation id, so the same thread became two issues.
   - New issues store ThreadKey; updates fill it if the issue had none.
4. **Ignore:** if no issue is found (after 3b) AND (From contains any `ignore_sender_contains` word OR subject contains any `ignore_subject_contains` word), the outcome is Ignored.
5. Otherwise process. The outcome is Created issue (no issue found) or Updated issue.

### 4. Tracker-check skip (D15)
- The trigger skips an email only if its subject starts with `[Tracker Check]` AND lowercased From equals config `alert_email_to` lowercased.
- The daily check excludes only such emails.

### 5. Decide (code)
- **haystack:** lowercase of subject + " " + the first body_max_chars of body.
- **category:**
  - If an issue exists and its Category is non-empty, keep that category.
  - Otherwise use the first `category_words` entry (in config order) where any word is a substring of the haystack.
  - Otherwise Other.
- **priority:** High if any `high_priority_words` word is a substring of the haystack. Otherwise the existing issue's priority, or Medium.
- **status:**
  - New if there is no existing issue.
  - The existing status if the existing issue's LastMessageId equals this email id. This is a re-run of our own earlier attempt (D5/D8).
  - Otherwise Waiting on Internal.
- **email count increment:** 0 if existing LastMessageId == this id, else 1. A new issue starts at 1.
- **title:** the AI title if, after trimming, it is a non-empty string. Otherwise the subject. Then cut to 80 characters.

### 6. AI guards (D10c, D11)
- **AiStatus:**
  - `unavailable` if the prompt action did not succeed.
  - `invalid_output` if it succeeded but structuredOutput is null, or `string(structuredOutput)` does not start with `{`.
  - Otherwise `ok`.
  - If AiStatus is not ok, the AI object is `{}`.
- **Text fields** (title, summary, latest_update, requester_name, draft_reply): use the value only if `string(x)` is non-empty after trim AND x is not an object or array. Otherwise use the code fallback:
  - summary: first 400 characters of body
  - latest_update: `Email from <from>: <subject>`
  - others: empty string
- **action_items:** use it only if `string(x)` starts with `[`, otherwise an empty array. Then take the first max_action_items. If more were given, Notes gets `AI proposed N action items; kept 10.`
- **suggested_done_task_keys:** an array if `string(x)` starts with `[`, otherwise empty. It is only ever written to Notes and never applied (D9).

### 7. Task key (unchanged)
- **text:** `trim(item.text)`, first task_text_max_chars characters.
- **norm:** lowercase, then remove each character in remove_chars.
- **TextKey:** `IssueKey + "|" + first task_key_max_chars of norm`.
- Empty text is skipped.

### 8. Due date
Exactly as due_date_rules.py: shape, real date, range of [received - 1 day, received + 400 days].

### 9. Past issues (D10b)
Only Resolved/Closed issues whose RequesterEmail equals this email's From. Top past_issues_top, newest modified first.

## Stores (SharePoint, live)

**Email Log**
- New columns: Attempts (number), RunId, AiStatus, PromptHash, TemplateVersion (text), StartedAt, FinishedAt (date).
- Outcome choices gain InProgress and Failed.
- MessageId is UNIQUE.

**Tasks:** TextKey is UNIQUE.

**Issue Tracker:** ConversationId is UNIQUE. ThreadKey (text, indexed) added in v1.2.0.

**Indexes:** every column used in any GetItems filter is indexed. `make_indexes.py` derives the list from the built
flows (not a hand list) and fails the release if a list needs more than 20.

**Read limit (live finding):** this licence tier refuses reads above 5,000 rows (`InvalidPaginationPolicy`).
The daily check therefore reads bounded windows (recent rows plus every Error/InProgress row), reads each task's
events by TaskKey, and reports any read that returned exactly 5,000 rows as TRUNCATED. Full-history checks are
`verify.js`, which pages through everything. Gate 3 refuses `ID gt 0` scans, `$top` > 5000 and pagination > 5000.

**Deploying after adding columns (live finding):** the flow service validates `item/<Column>` against a cached copy
of the list schema, so a save right after creating a column fails with `WorkflowOperationParametersExtraParameter`.
The deploy script retries; provision columns first, deploy later. Live 2026-12-09: saves failed for 11 minutes, then
succeeded within a minute of opening the flow in the Power Automate designer (Inference: opening the designer refreshes
the cached column list; one observation). Runbook: after adding columns, open the flow in the designer once, then deploy.

**AI Proposals** (new list)
- Columns: MessageId (UNIQUE), PromptHash, RawJson (multi-line), AiStatus, CreatedAt.
- Title = MessageId (first 255 characters).

## verify.js v2 (verify builder)
- **Vocabulary:** loaded from vocab.json at build time.
- **Stable check ids:** LOG-01..., ISS-.., TSK-.., EVT-.., TOT-.., AIP-...
- **Log check changes:**
  - Final outcomes plus InProgress/Error are valid.
  - InProgress older than stuck_after_minutes is reported as STUCK (a warning, not a fail).
  - Error is reported as RETRYABLE.
  - Failed is a final failure that is listed.
- **New proposal checks:** at most one AI Proposal per MessageId, and every proposal's MessageId is in the log.
- **Controls:** one planted violation per check id. Each must trip EXACTLY its own id and no other. Output: `controls caught N/N`.

## check_definitions.py new gates (definitions-gate builder)
1. The flow-1 trigger has `runtimeConfiguration.concurrency.runs == 1`.
2. Every SharePoint GetItems `$filter` interpolates only escaped values (`replace(...,'''','''''')`) or values from an allow-list of sanitised outputs (e.g. `outputs('Tag')`, `outputs('Cmd')?['num']` once quote-stripped, `variables('IssueKey')`).
3. No GetItems with filter `ID gt 0` unless it has a paginationPolicy. Every GetItems has `$top`.
4. Flow 1:
   - exactly one scope named `Catch` that runs after `Try` is Failed/TimedOut
   - no SharePoint PostItem/PatchItem outside `Try` except the `Claim*` and `Catch*` actions
5. No Send-mail action (`SendEmailV2`, `SendMailV2`, Graph `sendMail`) in flow 1.
6. The AI action (`aibuilderpredict_customprompt`) appears exactly once in flow 1. `outputs('AI')` is referenced only by actions in an allow-list.
7. All existing gates are kept.

## Golden set (rules + golden builder)
- About 40 synthetic fixtures. No real people's data: use example.com addresses and invented names.
- Each fixture has:
  - the email
  - an optional existing-issue row
  - an optional recorded AI response (raw structuredOutput, or a failure marker)
  - expected values: route, tag, command, category, priority, status, title, email-count increment, AiStatus, kept action items count, task keys, due dates, Notes markers
  - slice tags
- **Slices:** normal, command, ignore, threaded, rerun, hostile (tag injection, 300 items, tracker-check spoof, "mark all done" text), malformed_ai (missing keys, wrong types, empty strings, text not JSON, failure), dates, html_footer (marked known_failure: true where WP1 does not fix them).
- **golden_lint.py:** schema, unique ids, body-hash duplicates, minimum 3 per slice, no non-example.com addresses.
- **tests/test_rules.py:** runs rules.py over every fixture and compares to the expected values. Known failures must fail and are reported separately.
