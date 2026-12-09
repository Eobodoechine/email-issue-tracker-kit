"""Pure-Python reference implementation of WP1_SPEC.md "Reference semantics" sections 1-9.

Code decides, AI only proposes. Keyword lists and command senders come from config.json,
limits and normalisation from vocab.json; nothing is hard-coded here. The only I/O is
loading those two files at import. Entry point: process(fixture) -> dict of decisions.

Spec ambiguities resolved here (see also the golden fixtures' label_note):
  * existing_issue in a fixture IS the row found by ConversationId or tag (lookup is a store concern).
  * A new issue has no key yet; task keys use the placeholder NEW_ISSUE_KEY.
  * A tag or command number with no closing "]" is NONE (tag) / runs to end of subject (command).
  * ai == None (prompt never called) gives AiStatus 'skipped' and an empty AI object.
  * kept_action_items counts items after the cap, including items later skipped for empty text.
  * [Tracker Check] prefix match is case-insensitive (Power Automate startsWith is).
"""
import json
import os
from datetime import datetime

from due_date_rules import flow_due

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.environ.get("EIT_CONFIG") or os.path.join(_HERE, "config.json"), encoding="utf-8") as _f:
    CONFIG = json.load(_f)
with open(os.path.join(_HERE, "vocab.json"), encoding="utf-8") as _f:
    VOCAB = json.load(_f)

LIMITS = VOCAB["limits"]
NEW_ISSUE_KEY = "ISS-NEW"
TRACKER_CHECK_PREFIX = "[Tracker Check]"
TAG_OPEN = "[ISS-"
_DIGITS = "0123456789"


# ---------- helpers ----------
def pstring(x):
    """Power Automate-style string(): objects/arrays as compact JSON, null as empty."""
    if x is None:
        return ""
    if isinstance(x, str):
        return x
    return json.dumps(x, separators=(",", ":"))


def _text_field(x):
    """Section 6 text guard: non-empty after trim and not an object/array, else None."""
    if isinstance(x, (dict, list)):
        return None
    s = pstring(x).strip()
    return s or None


# ---------- 1. tag ----------
def parse_tag(subject):
    subject = subject or ""
    i = subject.rfind(TAG_OPEN)
    if i < 0:
        return "NONE"
    rest = subject[i + len(TAG_OPEN):]
    j = rest.find("]")
    if j < 0:
        return "NONE"
    t = rest[:j]
    if 1 <= len(t) <= LIMITS["tag_max_digits"] and all(c in _DIGITS for c in t):
        return t
    return "NONE"


# ---------- 1b. thread key (fallback match when Outlook assigns a new conversation id) ----------
def thread_key(subject):
    s = (subject or "").strip().lower()
    i = s.find("[iss-")
    if i >= 0:
        j = s[i:].find("]")
        s = s[:i] + ("" if j < 0 else s[i + j + 1:])
    p = s.strip()
    for _ in range(LIMITS["thread_prefix_passes"]):
        for pre in VOCAB["thread_prefixes"]:
            if p.startswith(pre):
                p = p[len(pre):].strip()
                break
    for _ in range(3):
        p = p.replace("  ", " ")
    if len(p) < LIMITS["thread_key_min_chars"]:
        return ""
    return p[:LIMITS["thread_key_max_chars"]]


def resolve_issue(existing, thread_issue, subject):
    """existing = what the tag/conversation lookup found; thread_issue = what the store returns for the
    thread query (same sender, open, recent). Returns (issue or None, matched_by)."""
    if existing:
        return existing, "id"
    if thread_key(subject) and thread_issue:
        return thread_issue, "thread"
    return None, "none"


# ---------- 1c. attachments: which reader handles each file (code decides; nothing is read twice) ----------
def attachment_ext(name):
    n = (name or "").lower()
    return n.rsplit(".", 1)[-1] if "." in n else ""


def attachment_kind(att):
    """Graph '@odata.type' -> 'fileAttachment' | 'itemAttachment' | 'referenceAttachment' | ''."""
    return (att.get("@odata.type") or "").rsplit(".", 1)[-1]


def attachment_handling(att):
    """att is a Graph attachment listed WITHOUT its content: {'@odata.type', name, size, isInline}.
    Returns how code reads it: text | ocr | convert | item, or 'skip: <reason>'. Mirrored by Att_plan in flow 1."""
    A = VOCAB["attachments"]
    kind, ext, size = attachment_kind(att), attachment_ext(att.get("name")), att.get("size") or 0
    if kind == "referenceAttachment":
        return "skip: link to a cloud file"
    if kind == "itemAttachment":  # an attached email/event: read as .eml -> PDF -> OCR
        return "skip: too large to convert" if size > A["max_bytes_convert"] else "item"
    if kind != "fileAttachment":
        return "skip: unknown attachment kind"
    if size > A["max_bytes"]:
        return "skip: too large"
    if ext in A["image_ext"] and (att.get("isInline") is True or size < A["small_image_bytes"]):
        return "skip: small or inline image"
    if ext in A["text_ext"]:
        return "text"
    if ext in A["ocr_ext"]:
        return "ocr"
    if ext in A["convert_ext"]:
        return "skip: too large to convert" if size > A["max_bytes_convert"] else "convert"
    return "skip: type not read"


def attachment_plan(atts):
    """Returns (plan for every attachment in Graph order, the ones to read). Reads at most max_per_email, in order.
    title '#n name' is the Email Attachments row key (one email can carry several files with the same name)."""
    plan = []
    for n, a in enumerate(atts or [], 1):
        name = a.get("name") or ""
        plan.append({"n": n, "id": a.get("id"), "name": name, "kind": attachment_kind(a), "ext": attachment_ext(name),
                     "size": a.get("size") or 0, "handling": attachment_handling(a), "title": ("#%d %s" % (n, name))[:255]})
    to_read = [p for p in plan if not p["handling"].startswith("skip")][:VOCAB["attachments"]["max_per_email"]]
    return plan, to_read


def attachment_row_handling(plan_entry, part):
    """What the Email Attachments row says: the read result if code read it, else why it was not read."""
    if part:
        return part["handling"]
    h = plan_entry["handling"]
    return h if h.startswith("skip") else "skip: over the per-email limit"


def attachment_part_handling(handling, text):
    """A read that gave no text is recorded as a failure, never dropped."""
    return "failed: %s gave no text" % handling if not text else handling


# ---------- 2. commands ----------
def parse_command(subject, frm):
    low = (subject or "").lower()
    kind, num = "none", ""
    for k, prefix in VOCAB["commands"].items():
        token = "[%s %s-" % (k, prefix.lower())
        if token in low:
            kind = k
            rest = low[low.rfind(token) + len(token):]
            j = rest.find("]")
            num = (rest if j < 0 else rest[:j]).replace("'", "")
            break
    senders = [s.lower() for s in CONFIG["command_senders"]]
    allowed = (frm or "").lower() in senders
    return {"kind": kind, "num": num, "allowed": allowed}


def command_runs(cmd):
    return cmd["kind"] != "none" and cmd["allowed"]


# ---------- 3. routing ----------
def claim_decision(claim_row):
    """'proceed' | 'duplicate' | 'failed_attempt_cap'."""
    if not claim_row:
        return "proceed"
    outcome = claim_row.get("Outcome")
    attempts = claim_row.get("Attempts") or 0
    if outcome in VOCAB["outcomes"]["final"]:
        return "duplicate"
    if outcome in VOCAB["outcomes"]["retryable"] and attempts >= LIMITS["max_attempts"]:
        return "failed_attempt_cap"
    return "proceed"


def is_ignored(frm, subject):
    f, s = (frm or "").lower(), (subject or "").lower()
    return any(w in f for w in CONFIG["ignore_sender_contains"]) or any(
        w in s for w in CONFIG["ignore_subject_contains"])


# ---------- 4. tracker-check skip ----------
def is_tracker_check_skip(subject, frm):
    return (subject or "").lower().startswith(TRACKER_CHECK_PREFIX.lower()) and \
        (frm or "").lower() == CONFIG["alert_email_to"].lower()


# ---------- 5. decide ----------
def haystack(subject, body):
    return ((subject or "") + " " + (body or "")[:LIMITS["body_max_chars"]]).lower()


# ---------- 5a. client list (WP4_SPEC.md): code matches the sender's domain ----------
_PRI_RANK = {"low": 0, "medium": 1, "high": 2, "urgent": 3}
_PRI_NAME = {"low": "Low", "medium": "Medium", "high": "High", "urgent": "Urgent"}


def client_domains(text):
    """'Acme.com; @acme.co.uk, x.io' -> ['acme.com', 'acme.co.uk', 'x.io'] (spaces and '@' removed, ',' = ';')."""
    t = (text or "").lower().replace(" ", "").replace(",", ";").replace("@", "")
    return t.split(";")


def client_for(frm, clients):
    """First active client (list order) whose Domains contain the sender's exact domain, else None."""
    dom = (frm or "").strip().lower().split("@")[-1]
    for c in clients or []:
        if dom and dom in client_domains(c.get("Domains")):
            return c
    return None


def client_priority(c):
    """A client's priority if it is one of Low/Medium/High/Urgent (any case), else '' (ignored)."""
    p = ((c or {}).get("Priority") or "").strip().lower()
    return _PRI_NAME.get(p, "")


def client_category(c):
    return ((c or {}).get("Category") or "").strip()[:VOCAB["clients"]["category_max_chars"]]


def decide_category(hay, existing, client=None):
    if existing and (existing.get("Category") or "") != "":
        return existing["Category"]
    if client_category(client):
        return client_category(client)
    for name, words in CONFIG["category_words"]:
        if any(w in hay for w in words):
            return name
    return "Other"


def decide_priority(hay, existing, client=None):
    if any(w in hay for w in CONFIG["high_priority_words"]):
        base = "High"
    elif existing and (existing.get("Priority") or "") != "":
        base = existing["Priority"]
    else:
        base = "Medium"
    floor = client_priority(client)  # the client's priority is a floor: it can raise, never lower
    rank = lambda p: _PRI_RANK.get((p or "").lower(), 1)
    return floor if floor and rank(floor) > rank(base) else base


# ---------- 5b. context sheet: what the AI is told about the owner ----------
def context_text(rows):
    """Active rows in SortOrder -> '## Title\nBody' blocks joined by a blank line, cut to max_chars."""
    blocks = ["## " + (r.get("Title") or "") + "\n" + (r.get("Body") or "") for r in rows or []]
    return "\n\n".join(blocks)[:VOCAB["context"]["max_chars"]]


def context_block(rows):
    t = context_text(rows)
    return "" if not t else VOCAB["context"]["header"] + "\n" + t + "\n" + VOCAB["context"]["footer"] + "\n\n"


def signoff_text(rows):
    """The sign-off: Body of the first active row titled exactly Sign-off (case ignored, as SharePoint's Title eq
    filter does), trimmed and capped; '' when none."""
    for r in rows or []:
        if r.get("Active", True) and (r.get("Title") or "").lower() == VOCAB["context"]["signoff_title"].lower():
            return (r.get("Body") or "").strip()[:VOCAB["context"]["signoff_max_chars"]]
    return ""


def apply_signoff(draft, signoff):
    """Code puts the owner's sign-off on the AI draft: the prompt's fixed closing is removed, the sign-off appended."""
    d, s = (draft or ""), (signoff or "")
    if not s:
        return d
    closing = VOCAB["context"]["default_closing"]
    if d.lower().endswith(closing.lower()):
        d = d[:len(d) - len(closing)].strip()
    return d + "\n\n" + s


def decide_status(email_id, existing):
    if not existing:
        return "New"
    if existing.get("LastMessageId") == email_id:
        return existing.get("Status")
    return "Waiting on Internal"


def count_increment(email_id, existing):
    if existing and existing.get("LastMessageId") == email_id:
        return 0
    return 1


def decide_title(ai_title, subject):
    t = _text_field(ai_title)
    return (t if t is not None else (subject or ""))[:80]


# ---------- 6. AI guards ----------
def ai_status_and_object(ai):
    if ai is None:
        return "skipped", {}
    if ai.get("status") != "Succeeded":
        return "unavailable", {}
    so = ai.get("structuredOutput")
    if so is None or not pstring(so).startswith("{"):
        return "invalid_output", {}
    if isinstance(so, dict):
        return "ok", so
    try:  # a JSON string that starts with '{'
        parsed = json.loads(so)
        return "ok", parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return "ok", {}


def _list_guard(x):
    if isinstance(x, list):
        return x
    if isinstance(x, str) and x.startswith("["):
        try:
            v = json.loads(x)
            return v if isinstance(v, list) else []
        except ValueError:
            return []
    return []


def guarded_fields(ai_obj, email):
    frm, subj = email.get("from", ""), email.get("subject", "")
    out = {}
    out["summary"] = _text_field(ai_obj.get("summary")) or (email.get("body") or "")[:400]
    out["latest_update"] = _text_field(ai_obj.get("latest_update")) or "Email from %s: %s" % (frm, subj)
    out["requester_name"] = _text_field(ai_obj.get("requester_name")) or ""
    out["draft_reply"] = _text_field(ai_obj.get("draft_reply")) or ""
    items = _list_guard(ai_obj.get("action_items"))
    cap = LIMITS["max_action_items"]
    out["action_items"] = items[:cap]
    notes = []
    if len(items) > cap:
        notes.append("AI proposed %d action items; kept %d." % (len(items), cap))
    done = [pstring(k) for k in _list_guard(ai_obj.get("suggested_done_task_keys"))
            if not isinstance(k, (dict, list))]
    if done:
        notes.append("AI suggested done (not applied): " + ", ".join(done))
    out["notes"] = "\n".join(notes)
    out["suggested_done_task_keys"] = done
    return out


# ---------- 7. task text / key ----------
def task_text(item):
    if not isinstance(item, dict):
        return ""
    t = item.get("text")
    if isinstance(t, (dict, list)) or t is None:
        return ""
    return pstring(t).strip()[:LIMITS["task_text_max_chars"]]


def task_key(issue_key, text):
    norm = text.lower() if VOCAB["task_key_normalisation"]["lowercase"] else text
    for ch in VOCAB["task_key_normalisation"]["remove_chars"]:
        norm = norm.replace(ch, "")
    return issue_key + "|" + norm[:LIMITS["task_key_max_chars"]]


# ---------- 8. due date ----------
def due_date(item, received_iso):
    raw = item.get("due_date") if isinstance(item, dict) else None
    if not isinstance(raw, str):
        return None
    return flow_due(raw, received_iso)


# ---------- 9. past issues ----------
def past_issues(frm, issues):
    """Resolved/Closed issues from the same requester, newest modified first, top N."""
    f = (frm or "").strip().lower()
    hits = [i for i in issues
            if i.get("Status") in ("Resolved", "Closed")
            and (i.get("RequesterEmail") or "").strip().lower() == f]
    hits.sort(key=lambda i: i.get("Modified") or "", reverse=True)
    return hits[:LIMITS["past_issues_top"]]


# ---------- 10. follow-ups: who owes the next email (WP3_SPEC.md) ----------
# A conversation can have two system tasks, each keyed so no AI task text can ever collide with it
# (task_key() removes spaces; these keys contain them):
#   "Reply to <party>: <subject>"          we owe an answer  -> issue Waiting on Internal
#   "Get a reply from <party>: <subject>"  they owe an answer -> issue Waiting on Customer
# Every message moves the state one step (followup_step). The backfill replays a conversation's messages in
# order through the same step, so "backfilled" and "live" can never disagree.
FU = VOCAB["followups"]
_PUNCT = ".,!?;:'\"()[]{}<>-_/\\*|~`@#$%^&+=\t\r"


def my_addresses():
    return [a.lower() for a in CONFIG.get("my_addresses", [])]


def addr_list(x):
    """'a@x.com; B@y.com' or ['a@x.com', ...] -> ['a@x.com', 'b@y.com'] (lowercase, no blanks)."""
    if isinstance(x, list):
        parts = x
    else:
        parts = (x or "").replace(",", ";").split(";")
    return [p.strip().lower() for p in parts if p and p.strip()]


def unique_text(body):
    """The new part of a plain-text message: stops at quoted history (for sources without Graph's uniqueBody)."""
    out = []
    for line in (body or "").replace("\r", "").split("\n"):
        low = line.strip().lower()
        if low.startswith(">"):
            continue
        if (low.startswith("on ") and low.endswith("wrote:")) or any(low.startswith(m) for m in FU["quote_markers"]):
            break
        out.append(line)
    return "\n".join(out).strip()


def _norm_line(t):
    """Lower-case, punctuation -> space, collapse runs of spaces (4 passes), pad with one space each side.
    Written as plain replaces so flow expressions can do exactly the same (tests/test_followups_flow.py)."""
    t = t.lower()
    for ch in _PUNCT + "\n":
        t = t.replace(ch, " ")
    for _ in range(4):
        t = t.replace("  ", " ")
    return " " + t.strip() + " "


def _strip_words(padded, words):
    """Remove every listed whole word: spaces are doubled first so neighbouring words do not share a space."""
    t = padded.replace(" ", "  ")
    for w in words:
        t = t.replace(" " + w + " ", " ")
    return t.strip()


def is_closing_remark(text):
    """True only for a short sign-off such as "Thanks so much!" (no question, no request, first line all thanks-words).
    Empty text is NOT a closing remark (it may carry an attachment): the task is kept."""
    t = (text or "").replace("\r", "").strip()
    if not t or len(t) > FU["closing_max_chars"] or "?" in t:
        return False
    padded = _norm_line(t)
    if any(" " + p + " " in padded for p in FU["request_phrases"]):
        return False
    return _strip_words(_norm_line(t.split("\n")[0]), FU["closing_words"]) == ""


def _party(addrs, me):
    others = [a for a in addrs if a not in me]
    return others[0] if others else ""


def _ignored_party(addr):
    return any(w in addr for w in CONFIG["ignore_sender_contains"])


def _fyi_forward(subject):
    """A forward I send is FYI unless await_on_forwards is true (corporate mailboxes forward a lot)."""
    return (not FU["await_on_forwards"]) and (subject or "").strip().lower().startswith(tuple(FU["forward_prefixes"]))


def followup_step(state, msg, me=None):
    """One message moves the follow-up state. msg: {id, from, to, cc, sent, subject, text}; text = the new part only.
    state: {"reply": open|None, "await": open|None}; open = {"party", "since", "count", "opened_by"}.
    Returns (new_state, events). events: ("open"|"reopen"|"nudge"|"done", kind, msg_id)."""
    me = me if me is not None else my_addresses()
    st = {"reply": state.get("reply"), "await": state.get("await")}
    ev = []
    frm, to = (msg.get("from") or "").strip().lower(), addr_list(msg.get("to"))
    subject, text, mid = msg.get("subject") or "", msg.get("text") or "", msg.get("id")
    closing = is_closing_remark(text)
    ignored_subject = any(w in subject.lower() for w in CONFIG["ignore_subject_contains"])
    if frm in me:                                   # I wrote
        if st["reply"]:
            ev.append(("done", "reply", mid)); st["reply"] = None
        party = _party(to, me)
        if not party or _ignored_party(party) or ignored_subject or closing or _fyi_forward(subject):
            return st, ev
        if st["await"]:
            st["await"] = dict(st["await"], count=st["await"]["count"] + 1); ev.append(("nudge", "await", mid))
        else:
            st["await"] = {"party": party, "since": msg.get("sent"), "count": 1, "opened_by": mid}
            ev.append(("open", "await", mid))
        return st, ev
    # they wrote
    if st["await"]:                                 # any answer from anyone but me closes "Get a reply"
        ev.append(("done", "await", mid)); st["await"] = None
    direct = any(a in me for a in to)
    if not direct or _ignored_party(frm) or ignored_subject or closing:
        return st, ev
    if st["reply"]:
        st["reply"] = dict(st["reply"], count=st["reply"]["count"] + 1); ev.append(("nudge", "reply", mid))
    else:
        st["reply"] = {"party": frm, "since": msg.get("sent"), "count": 1, "opened_by": mid}
        ev.append(("open", "reply", mid))
    return st, ev


def followup_replay(messages, me=None):
    """Backfill: replay a conversation oldest-first. Returns (final state, all events)."""
    st, evs = {"reply": None, "await": None}, []
    for m in sorted(messages, key=lambda m: (m.get("sent") or "", m.get("id") or "")):
        st, ev = followup_step(st, m, me)
        evs += ev
    return st, evs


def followup_candidate(msg, me=None):
    """Would this message, on its own, open (or nudge) a follow-up? -> 'await' | 'reply' | ''. Same tests as followup_step."""
    me = me if me is not None else my_addresses()
    frm, to = (msg.get("from") or "").strip().lower(), addr_list(msg.get("to"))
    if any(w in (msg.get("subject") or "").lower() for w in CONFIG["ignore_subject_contains"]) or is_closing_remark(msg.get("text")):
        return ""
    if frm in me:
        party = _party(to, me)
        return "await" if party and not _ignored_party(party) and not _fyi_forward(msg.get("subject")) else ""
    return "reply" if any(a in me for a in to) and not _ignored_party(frm) else ""


def followup_final(messages, me=None):
    """The backfill's shortcut, no loop over the whole conversation: only the trailing run of messages from the
    last speaker's side matters (the first message of that run closes the other side's task). Equal to
    followup_replay(...)[0] for every conversation: tests/test_followups.py checks that on random conversations."""
    me = me if me is not None else my_addresses()
    msgs = sorted(messages, key=lambda m: (m.get("sent") or "", m.get("id") or ""))
    if not msgs:
        return {"reply": None, "await": None}
    mine = lambda m: (m.get("from") or "").strip().lower() in me
    side = mine(msgs[-1])
    k = len(msgs)
    while k > 0 and mine(msgs[k - 1]) == side:
        k -= 1
    kind = "await" if side else "reply"
    cands = [m for m in msgs[k:] if followup_candidate(m, me) == kind]
    if not cands:
        return {"reply": None, "await": None}
    first = cands[0]
    party = _party(addr_list(first.get("to")), me) if side else (first.get("from") or "").strip().lower()
    st = {"party": party, "since": first.get("sent"), "count": len(cands), "opened_by": first.get("id")}
    return {"reply": None if side else st, "await": st if side else None}


def graph_to_msg(g):
    """A Graph message (as the backfill reads it) -> the shape followup_* use. Only the first max_recipients To
    addresses count, exactly as the flow reads them."""
    to = [(((r or {}).get("emailAddress") or {}).get("address") or "").lower()
          for r in (g.get("toRecipients") or [])[:FU["max_recipients"]]]
    return {"id": g.get("id"), "from": ((((g.get("from") or {}).get("emailAddress") or {}).get("address")) or "").lower(),
            "to": [a for a in to if a], "sent": g.get("receivedDateTime"), "subject": g.get("subject") or "",
            "text": (g.get("uniqueBody") or {}).get("content") or ""}


def backfill_conversation(graph_msgs, skip_folders=(), me=None):
    """Backfill of one conversation (Graph messages, oldest first): drafts and messages in skipped folders
    (Drafts, Deleted Items, Junk) do not count. Returns followup_final's state."""
    msgs = [graph_to_msg(g) for g in graph_msgs if not g.get("isDraft") and g.get("parentFolderId") not in skip_folders]
    return followup_final(msgs, me)


def followup_task_text(kind, party, subject):
    t = FU["reply_text" if kind == "reply" else "await_text"].format(party=party, subject=(subject or "(no subject)").strip())
    return t[:LIMITS["task_text_max_chars"]]


def followup_task_key(issue_key, kind):
    return issue_key + "|" + FU["reply_key" if kind == "reply" else "await_key"]


def signoff_status(current):
    """A sign-off from them ("Thanks!") means nobody owes a reply: the issue is In Progress, never Waiting on Internal.
    Resolved/Closed stay as a person set them."""
    return current if current in ("Resolved", "Closed") else "In Progress"


def followup_status(state, current):
    """Issue status from the follow-up state. Resolved/Closed are a person's decision and are never changed here."""
    if current in ("Resolved", "Closed"):
        return current
    if state.get("reply"):
        return "Waiting on Internal"
    if state.get("await"):
        return "Waiting on Customer"
    return current


# ---------- entry point ----------
def process(fixture):
    email = fixture["email"]
    subject, frm = email.get("subject", ""), email.get("from", "")
    existing = fixture.get("existing_issue")

    if is_tracker_check_skip(subject, frm):
        return {"route": "tracker_skip"}
    claim = claim_decision(fixture.get("claim_row"))
    if claim != "proceed":
        return {"route": claim}

    tag = parse_tag(subject)
    cmd = parse_command(subject, frm)
    if command_runs(cmd):
        return {"route": "command", "tag": tag, "command": cmd}
    existing, matched_by = resolve_issue(existing, fixture.get("thread_issue"), subject)
    if not existing and is_ignored(frm, subject):
        return {"route": "ignored", "tag": tag, "command": cmd}

    hay = haystack(subject, email.get("body"))
    status_ai, ai_obj = ai_status_and_object(fixture.get("ai"))
    g = guarded_fields(ai_obj, email)
    issue_key = existing["IssueKey"] if existing else NEW_ISSUE_KEY
    keys, dues = [], []
    for item in g["action_items"]:
        text = task_text(item)
        if not text:
            continue
        keys.append(task_key(issue_key, text))
        dues.append(due_date(item, email["received"]))
    return {
        "route": "updated" if existing else "created",
        "tag": tag,
        "thread_key": thread_key(subject),
        "matched_by": matched_by,
        "command": cmd,
        "category": decide_category(hay, existing, client_for(frm, fixture.get("clients"))),
        "priority": decide_priority(hay, existing, client_for(frm, fixture.get("clients"))),
        "status": decide_status(email.get("id"), existing),
        "title": decide_title(ai_obj.get("title"), subject),
        "count_increment": count_increment(email.get("id"), existing),
        "ai_status": status_ai,
        "kept_action_items": len(g["action_items"]),
        "task_keys": keys,
        "due_dates": dues,
        "notes": g["notes"],
        "summary": g["summary"],
        "latest_update": g["latest_update"],
        "requester_name": g["requester_name"],
        "draft_reply": g["draft_reply"],
        "suggested_done_task_keys": g["suggested_done_task_keys"],
    }
