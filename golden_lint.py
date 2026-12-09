"""Lint the golden fixtures: schema, unique ids, duplicate body hashes, >=3 per slice,
and no email addresses outside example.com except config.json command_senders/alert_email_to.
Exit non-zero on any failure."""
import glob
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROUTES = {"duplicate", "failed_attempt_cap", "command", "ignored", "created", "updated", "tracker_skip"}
SLICES = {"normal", "command", "ignore", "threaded", "rerun", "hostile", "malformed_ai", "dates", "html_footer", "claim", "clients"}
REQUIRED_SLICES = ["normal", "command", "ignore", "threaded", "rerun", "hostile", "malformed_ai", "dates", "html_footer"]
EXPECTED_KEYS = {"route", "tag", "thread_key", "matched_by", "command", "category", "priority", "status", "title", "count_increment",
                 "ai_status", "kept_action_items", "task_keys", "due_dates", "notes_contains"}
PROCESS_KEYS = {"category", "priority", "status", "title", "count_increment", "ai_status",
                "kept_action_items", "task_keys", "due_dates"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def main():
    cfg = json.load(open(os.environ.get("EIT_CONFIG") or os.path.join(HERE, "config.json"), encoding="utf-8"))
    allowed_addr = {a.lower() for a in cfg["command_senders"] + [cfg["alert_email_to"]]}
    errs = []
    files = sorted(glob.glob(os.path.join(HERE, "golden", "*.json")))
    if not files:
        errs.append("no fixtures found")
    ids, hashes, per_slice = {}, {}, {}
    for p in files:
        name = os.path.basename(p)
        try:
            fx = json.load(open(p, encoding="utf-8"))
        except ValueError as e:
            errs.append("%s: invalid JSON (%s)" % (name, e))
            continue

        def bad(msg):
            errs.append("%s: %s" % (name, msg))
        for k in ("id", "title", "slices", "email", "existing_issue", "claim_row", "ai", "expected"):
            if k not in fx:
                bad("missing key %s" % k)
        if not isinstance(fx.get("id"), str) or fx.get("id") + ".json" != name:
            bad("id must equal file name without .json")
        if fx.get("id") in ids:
            bad("duplicate id")
        ids[fx.get("id")] = name
        if not isinstance(fx.get("known_failure", False), bool):
            bad("known_failure must be bool")
        if fx.get("known_failure") and not fx.get("known_failure_reason"):
            bad("known_failure needs known_failure_reason")
        sl = fx.get("slices")
        if not isinstance(sl, list) or not sl or not all(s in SLICES for s in sl):
            bad("slices must be a non-empty list from %s" % sorted(SLICES))
        else:
            for s in sl:
                per_slice[s] = per_slice.get(s, 0) + 1
        em = fx.get("email")
        if not isinstance(em, dict) or not all(isinstance(em.get(k), str) for k in
                                               ("id", "conversationId", "subject", "from", "received", "body")):
            bad("email needs string id, conversationId, subject, from, received, body")
        else:
            h = hashlib.sha256(em["body"].encode()).hexdigest()
            key = (h, em["subject"])
            if key in hashes and em["body"].strip():
                # same body is only a duplicate when the subject also matches (claim fixtures reuse on purpose)
                bad("duplicate body+subject with %s" % hashes[key])
            hashes[key] = name
        ex = fx.get("existing_issue")
        if ex is not None and not (isinstance(ex, dict) and set(ex) >= {"IssueKey", "Category", "Priority", "Status", "LastMessageId", "EmailCount"}):
            bad("existing_issue must be null or have IssueKey, Category, Priority, Status, LastMessageId, EmailCount")
        ti = fx.get("thread_issue")
        if ti is not None and not (isinstance(ti, dict) and set(ti) >= {"IssueKey", "Category", "Priority", "Status", "LastMessageId", "EmailCount"}):
            bad("thread_issue must be null/absent or have IssueKey, Category, Priority, Status, LastMessageId, EmailCount")
        cr = fx.get("claim_row")
        if cr is not None and not (isinstance(cr, dict) and set(cr) >= {"Outcome", "Attempts"}):
            bad("claim_row must be null or have Outcome, Attempts")
        ai = fx.get("ai")
        if ai is not None and not (isinstance(ai, dict) and ai.get("status") in ("Succeeded", "Failed") and "structuredOutput" in ai):
            bad("ai must be null or {status Succeeded|Failed, structuredOutput}")
        e = fx.get("expected")
        if not isinstance(e, dict):
            bad("expected must be an object")
        else:
            if e.get("route") not in ROUTES:
                bad("expected.route invalid")
            extra = set(e) - EXPECTED_KEYS
            if extra:
                bad("unknown expected keys %s" % sorted(extra))
            if e.get("route") in ("created", "updated"):
                miss = PROCESS_KEYS - set(e)
                if miss:
                    bad("expected missing %s for route %s" % (sorted(miss), e.get("route")))
            if "command" in e and not (isinstance(e["command"], dict) and set(e["command"]) == {"kind", "num", "allowed"}):
                bad("expected.command needs kind, num, allowed")
        for s in strings(fx):
            for addr in EMAIL_RE.findall(s):
                a = addr.lower().rstrip(".")
                if not (a.endswith("@example.com") or a.endswith(".example.com") or a in allowed_addr):
                    bad("email address outside example.com: %s" % addr)
    for s in REQUIRED_SLICES + ["claim"]:
        if per_slice.get(s, 0) < 3:
            errs.append("slice %s has %d fixtures (need >= 3)" % (s, per_slice.get(s, 0)))
    print("golden_lint: %d fixtures; slices %s" % (len(files), dict(sorted(per_slice.items()))))
    for e in errs:
        print("FAIL", e)
    print("golden_lint:", "FAIL" if errs else "PASS")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
