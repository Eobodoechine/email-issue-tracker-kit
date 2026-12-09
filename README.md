# Email Issue Tracker: build kit (template 1.5.0)

An email agent template for Microsoft Power Platform (Power Automate, SharePoint, Dataverse, an AI Builder prompt).
It reads one mailbox, keeps an issue tracker and task list, tracks who owes the next email, and drafts replies.

Rule: code decides, the AI only proposes. Every step is a script or a gate.

- **Install:** `README_BUILD.md`, in order.
- **Tell it about your work:** fill in `templates/clients_template.csv` and `templates/agent_context_template.csv`, then run the importer (README section 2b).
- **Exact rules:** `WP1_SPEC.md` to `WP4_SPEC.md`.
- **What was tested live and what it found:** `LIVE_TEST_LOG.md`.
- **Check everything:** `python3 release.py` (25 gates). `python3 release.py --package` adds the live-evidence checks and builds the solution zip.

The kit holds no tenant settings: copy `config.example.json` to `config.json` and fill in your own site, lists and mailbox.
