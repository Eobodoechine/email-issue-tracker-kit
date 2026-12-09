# WP4: client list, context sheet, sign-off, and proof against the real cloud (template 1.5.0)

Rule: code decides, the AI only proposes. Every rule below has a reference function in `rules.py`, a flow expression built by `build_flows.py`, a parity test with planted mutations, and a live test row in `LIVE_TEST_LOG.md`.

## 1. Client list (SharePoint list "Clients")
- Columns: Title (company), Domains, Priority, Category, Owner, Notes, Active (default yes).
- **Match:** the sender's exact domain, the text after the @, in lower case. A row's Domains is split on `;` or `,`, with spaces and `@` removed. Only active rows count, the first 500 by ID. The first matching row wins. A subdomain does not match its parent: `mail.acme.com` is not `acme.com`. (`rules.client_for`)
- **Priority is a floor:** the client's priority (Low < Medium < High < Urgent, any case) can raise the computed priority but never lower it. An invalid value is ignored. (`rules.decide_priority`)
- **Category:** used only for a new issue. An existing issue keeps its category. It is cut to 50 characters. (`rules.decide_category`)

## 2. Agent Context (SharePoint list "Agent Context")
- Columns: Title (section), Body, SortOrder, Active.
- **What the AI sees:** active rows in SortOrder, written as `## Title`, a new line and then the Body, joined by a blank line, cut to 4,000 characters. This is wrapped in a header and a footer and put before the email text the AI reads. (`rules.context_text`, `rules.context_block`)
- **Version stamp:** every stored AI answer records which version of the context it saw. AI Proposals PromptHash is `<prompt hash>|ctx:<newest Modified time>`.
- **What the context cannot do:** change any rule. Status, priority, category, tasks and follow-ups are decided by code.

## 3. Sign-off (code, not AI)
- **Why:** live row 35 showed that the prompt's own rule ends every draft with "Best regards," and no name, so a sign-off written in the context is ignored.
- **Rule:** if an active Agent Context row is titled exactly `Sign-off` (any case), its Body, trimmed and cut to 200 characters, is the sign-off. Code removes a trailing "Best regards," (any case) from the AI draft and adds a blank line and then the sign-off. With no Sign-off row, the draft is unchanged. (`rules.signoff_text`, `rules.apply_signoff`; flow actions Signoff_row, Signoff_text and Draft_text)
- **Known limit:** the Outlook draft is created through Graph `createReply` with a plain-text comment, and its line breaks are flattened. This is open; see section 7.

## 4. Templates and the importer
- **Templates:**
  - `templates/clients_template.csv` has the columns Company, Domains, Priority, Category, Owner, Notes and Active. Rows that start with `#` are examples and are skipped.
  - `templates/agent_context_template.csv` has the columns Section, Text, SortOrder and Active. It has ten sections, including Reply style and Sign-off. A row whose Text is blank or starts with TODO is skipped.
- **Running it:** `python3 make_context_import.py` builds `out/import_context.js`. Paste it on your SharePoint site and choose the two files. Then run `importContext({dryRun: true})`, which writes nothing, and then `importContext()`.
- **Code decides each row:**
  - It rejects a row with no valid domain, a priority that is not blank/Low/Medium/High/Urgent, or Domains over 255 characters.
  - It rejects a company that is repeated, or a domain already claimed by an earlier row (the flow would take the first match).
  - It rejects a section that is repeated, or a SortOrder that is not a whole number of 0 or more.
  - If any row is rejected, nothing is written.
  - It warns when the active context text is over 4,000 characters, or when there are more rows than the flow reads.
  - Rows are upserted by Title, so running the import twice changes nothing.

## 5. New gates (`release.py`, 25 gates; `--package` adds the strict checks)
- **Gate 14, references resolve.** Every `outputs/body/actions/result('X')` names an action or trigger of the same flow, `items('X')` an enclosing loop, and `variables('v')` an initialized variable. Action names are unique. (Feathers: flow JSON has no compiler, so this is ours.)
- **Gate 15, no `createArray()` without arguments.** It fails in the cloud. An empty array is written `json('[]')`.
- **Cloud-behaviour register** (`registers/cloud_behaviors.json`, `cloud_behaviors.py`): 152 edge cases cover every function the flows use. Each case records what the real cloud returned (`--probe` builds a flow that asks it; `--record` saves the answers). The gate fails if `expr_eval.py` disagrees with the cloud, or if the generator starts using a function the register does not cover. `--strict` also fails while any case is unanswered.
- **Bug register** (`registers/bugs.json`, `check_registers.py`): every live-log row that reports a failure must be cited by a bug. Every bug names the checks that catch its whole class, and each check must exist and run in a release gate.
- **Feature register** (`registers/features.json`): every feature cites live-log rows that passed. `--strict` refuses to package a feature with no live evidence.
- **Reproducible build:** two builds under different Python hash seeds must give byte-identical flows.
- **Live-bug classes** (`tests/test_bug_classes.py`): a backfill never opens anything for a conversation that a live flow already logged, and every Email Log row has ReceivedAt.

## 6. How live tests are run (from the books)
- **Watch it fail:** every new check ships with planted mutations that it must catch. A mutation that cannot change any result (an equivalent mutant) is replaced, not counted.
- **Wait on a condition:** a live test polls the stored rows until a named condition holds, or fails at a time limit. It never sleeps a fixed time.
- **Absence checks:** to check that something did not happen, first prove that something later was processed. Example: the command email's own log row was final before checking that it opened no issue.
- **Round-trip:** whatever the importer writes is read back field by field.
- **Evidence before a fix:** a fix starts from captured evidence, and a fix is closed only with a live row and a check for its class.

## 7. Open items
- Line breaks in Outlook drafts: probe whether the `createReply` comment keeps `<br>` or needs an HTML body.
- Not yet built, written down so they are not lost (see the book synthesis):
  - a redacted support bundle for remote diagnosis
  - per-decision trace rows
  - a change manifest with a generated-JSON diff
  - a test-data builder for the golden fixtures
  - fast and slow gate tiers
  - an impact report on already-stored rows before a behaviour change
