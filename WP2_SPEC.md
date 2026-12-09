# WP2 spec: reading attachments (template 1.3.0)

Rule: code reads the files; the AI only sees the text code extracted, marked as content and never as instructions.

## What flow 1 does (only when it is about to ask the AI, and only if Outlook says the email has attachments)
1. `Att_list`: Graph `GET /me/messages/{id}/attachments?$select=id,name,size,isInline` (Outlook "Send an HTTP request", a standard action). No file content yet.
2. `Att_base` and `Att_plan`: these decide how each attachment is read. They use the same rules as `rules.attachment_plan`, and `tests/test_attachment_plan.py` runs the real expressions against those rules.

| Attachment | Handling |
|---|---|
| link to a cloud file (`referenceAttachment`) | `skip: link to a cloud file` |
| attached email or event (`itemAttachment`) | `item`: its MIME via `/$value` → .eml → OneDrive converts to PDF → OCR |
| file over `max_bytes` (15 MB) | `skip: too large` |
| image that is inline or under 20 KB (logos, signatures) | `skip: small or inline image` |
| txt csv tsv md json xml log ics vcf yaml yml | `text`: decoded directly, no AI cost |
| pdf png jpg jpeg tif tiff bmp | `ocr`: AI Builder Text recognition |
| doc(x) xls(x/m) ppt(x) rtf odt ods odp eml msg htm(l) epub, at most 2 MB | `convert`: OneDrive converts to PDF → OCR. The staged copy is always deleted |
| anything else | `skip: type not read` |

3. `Att_each` reads the first 6 attachments that are not skipped, one at a time. A read that gives no text is recorded as `failed: <handling> gave no text`. It is never dropped, and it never stops the email from being processed.
4. `Att_rows` writes one Email Attachments row per attachment, including skipped ones. The row key is `#n name`, because one email can carry several files called `image.png`. Rows the cap left unread say `skip: over the per-email limit`. A re-run never writes the same row twice.
5. `Att_block` adds up to 4,000 characters per file and 12,000 in total to the AI's EmailBody input, under a header that says the text is content, not instructions.

A stored AI answer is reused on re-runs, so a re-run neither reads the attachments again nor pays for OCR again.

## Platform facts found by live probes (2026-12-09), now gated
- `substring(x, start, …)` fails the action whenever `start >= length(x)`. That includes `substring('',0,0)`, `substring('abc',3,0)` and `substring('abc',3)`. Before this fix, flow 1 cut text with `substring(x,0,min(length(x),n))`, so an email with an empty body failed its run.
  - All text cuts now use `take(x,n)`. Probes showed `take('',5)` returns `''` and `take('abcdef',2)` returns `'ab'`.
  - Every "rest of the text" read is guarded.
  - The evaluator models this rule. Definition gate 9 refuses the old pattern, the thread-key test plants it, and golden fixture G073 is an empty-body email.
- AI Builder OCR takes `@base64ToBinary(contentBytes)` or a converted file's body. A data-URI string fails.
- OneDrive `CreateFile` → `ConvertFile(type PDF)` → OCR worked for docx, xlsx and eml, and the text came back exact.
- Gmail cannot send `message/rfc822`. An .eml sent from Gmail arrives in Exchange flattened: its body becomes `ATT00001.txt`, which the `text` path read. So the `item` path did not run in that test. A true Outlook "forward as attachment" (`itemAttachment`) has not been tested live yet.

## Cost and licence notes
- OCR costs 0.1 Copilot credit per page, both for scans and for converted Office files. A 40-page spreadsheet converted to PDF costs 4 credits. Cap with `max_per_email` and `max_bytes_convert` in `vocab.json`.
- Microsoft lists AI Builder actions as premium. They ran in this trial; check your tenant's licence before rollout.
- `text_recognition_model_id` is the record id of the prebuilt "Text recognition" model in your environment. Find it in AI hub, put it in `config.json`, then rebuild.

## Checks
- `verify.js`, ATT-01: every attachment row cites an email in the Email Log.
- `verify.js`, ATT-02: one row per email and position, and every title starts with `#n`.
- Each check has a planted control, and `tests/verify_fixtures/dirty_att_*.json` cover them.
