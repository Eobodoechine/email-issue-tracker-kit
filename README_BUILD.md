# Email Issue Tracker: build kit (template 1.5.0)

Rule: code decides, AI only proposes. Every step below is a script or a gate.

## 1. Configure
Copy `config.example.json` to `config.json` and fill in your site, list ids, owner address, command senders and connections.
Attachments (1.3.0) also need three more settings:
- `attachments_list_id`: the Email Attachments list.
- `text_recognition_model_id`: the AI Builder prebuilt "Text recognition" model id, from AI hub.
- `connection_references.od`: a OneDrive for Business connection, used to convert Office files to PDF.

Follow-ups and backfill (1.4.0) need these settings:
- `my_addresses`: every address of the mailbox owner, lower-case.
- `tracker_state_list_id`: from `out/provision_wp1.js`.
- `backfill_window_days`, default 365.
- `backfill_per_run`, default 25.
- `backfill_every_hours`, default 3.
Client list and context sheet (1.5.0) need two more settings, both printed by `out/provision_wp1.js`:
- `clients_list_id`: the Clients list.
- `context_list_id`: the Agent Context list.

Keep `test_hooks: false`; `release.py --package` refuses to package when it is true.

## 2. Create the SharePoint stores (paste each script in the browser console on your SharePoint site)
1. `provision-sharepoint-lists.js`: the base lists.
2. `out/provision_wp1.js`: claim and stamp columns, AI Proposals, ThreadKey, and unique MessageId/TextKey/ConversationId.
   It refuses to turn "unique" on if duplicates already exist.
3. `out/provision_indexes.js`: indexes every column the flows filter on (derived from the built flows).

## 2b. Tell the agent about your work (1.5.0)
1. Fill in `templates/clients_template.csv`: one row per client, with their email domains, a priority floor and a category. Delete the two `# example` rows, or leave them; they are skipped.
2. Fill in `templates/agent_context_template.csv`: replace each TODO with a few lines about you, your work, your people and your terms.
   - Put the exact sign-off for your drafts in the `Sign-off` row. Code applies it; the AI does not.
   - Leave a row as TODO to skip it.
3. Run `python3 make_context_import.py`, then paste `out/import_context.js` on your SharePoint site.
4. Choose the two files in the boxes at the top of the page, run `importContext({dryRun: true})`, read the report, then run `importContext()`.
5. Running it again is safe: rows are updated by name. To stop using a row, set Active to no.
See `WP4_SPEC.md` for the exact rules.

## 3. Build and gate
`python3 release.py` runs 25 gates in order and stops at the first failure. Among them:
- generate the flows
- due-date rules
- expression evaluator
- golden lint
- reference rules
- golden check: the real flow expressions on 73 fixtures, for parity and correctness
- thread-key parity with planted mutations
- attachment-plan parity with planted mutations
- follow-up rule, flow parity for flows 1 and 4, and backfill parity (each with planted mutations)
- definition gates (15, including "text cuts use take()", expression length, nesting, every reference resolves, and no createArray() without arguments)
- the cloud-behaviour register: 152 edge cases where `expr_eval.py` must give what the real cloud gave
- the bug and feature registers: every live failure has a check for its class, and every feature cites a live pass
- a reproducible build, live-bug class checks, the client/context/sign-off parity tests and the importer tests
- gate controls
- index plan
- the ledger checker build
- ledger checker tests (143 assertions, 25 checks incl. attachment rows and follow-ups)

`python3 release.py --package` does the same, plus the strict checks: every cloud case answered and every feature verified live. Then it writes `out/EmailIssueTracker_template.zip`.
To check the evaluator against your own tenant: `python3 cloud_behaviors.py --probe`, paste `out/probe_cloud.js` on your Dataverse org page, then read the result with `out/probe_cloud_read.js` and save it with `--record`. The probe uses no AI and sends no mail. Turn it off afterwards with `out/probe_cloud_off.js`.

## 4. Deploy
- Import the solution zip, or push the definitions:
  1. Run `python3 make_update.py` (add `--only <id-prefix>` for one flow).
  2. Paste `out/update_flows.gz.js` on your Dataverse org page.
  3. It prints the live hash next to the built hash. They must match.
- If you just added list columns, open the flow once in the Power Automate designer first, without saving.
  This refreshes the column list and avoids `WorkflowOperationParametersExtraParameter`. The script also retries.

The solution now has four flows:
- Process incoming email
- Daily check
- Process sent email
- Backfill

`make_update.py` creates the last two on the first deploy, using fixed ids.

The backfill starts working through your history as soon as it is turned on: newest first, 25 conversations every 3 hours. Its progress is in the Tracker State list and in the Email Log rows with Origin `backfill`.

## 5. Test
- Send test emails. Run the daily check (Run, then Run flow). Read the `[Tracker Check]` digest.
- Paste `out/verify.js` on the SharePoint site. It must print PASS with controls N/N.
- See `LIVE_TEST_LOG.md` for the trial results and `WP1_SPEC.md` for the exact rules.

## Known limits
- This licence tier reads at most 5,000 rows per call. The daily check reads bounded windows and flags any read
  that hits the cap. verify.js pages through everything.
- Thread fallback merges only the same sender's open issue from the last 30 days, with a subject key of 8 or more characters.
- Resubmitting a failed run in Power Automate needs a person to click the browser confirm box.
- Attachments: up to 6 are read per email, at most 4,000 characters each and 12,000 in total. OCR costs 0.1 Copilot credit per page.
  Microsoft lists AI Builder as premium. Check your licence. See `WP2_SPEC.md`.
- Power Automate's `substring()` fails when start >= length of the text, even substring('',0,0). Use `take()`; gate 9 enforces it.
- Drafts: line breaks are flattened in the Outlook draft (the reply comment is plain text). The sign-off is applied by code from the `Sign-off` context row.
- `createArray()` with no arguments fails in the cloud; gate 15 blocks it. See `registers/cloud_behaviors.json` for every other measured difference.
- Follow-ups read only the first 5 To addresses. A reply that comes in a brand-new thread with a different subject is not matched. See `WP3_SPEC.md`.
