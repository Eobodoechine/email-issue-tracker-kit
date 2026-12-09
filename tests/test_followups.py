"""Follow-up rule (rules.followup_step / followup_replay): who owes the next email. Run: python3 tests/test_followups.py"""
import copy, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ.setdefault("EIT_CONFIG", os.path.join(ROOT, "tests", "golden_config.json"))
import rules as R

ME, CL, CL2 = "owner@example.com", "client@acme.com", "boss@acme.com"
def m(i, frm, to, text="Can you send the signed lease?", subj="Unit 7 lease", day=1):
    return {"id": "m%d" % i, "from": frm, "to": to, "sent": "2026-11-%02dT10:00:00Z" % day, "subject": subj, "text": text}

CASES = [  # (name, messages, expected final kinds open, expected events)
    ("they wrote, I never answered", [m(1, CL, ME)], {"reply"}, [("open", "reply", "m1")]),
    ("I wrote, they never answered", [m(1, ME, CL)], {"await"}, [("open", "await", "m1")]),
    ("I chased three times", [m(1, ME, CL, day=1), m(2, ME, CL, "Following up on this.", day=4), m(3, ME, CL, "Any update?", day=9)],
     {"await"}, [("open", "await", "m1"), ("nudge", "await", "m2"), ("nudge", "await", "m3")]),
    ("back and forth, they spoke last", [m(1, CL, ME), m(2, ME, CL, "Here it is. When can you sign?", day=2), m(3, CL, ME, "Need one change to clause 4.", day=3)],
     {"reply"}, [("open", "reply", "m1"), ("done", "reply", "m2"), ("open", "await", "m2"), ("done", "await", "m3"), ("open", "reply", "m3")]),
    ("back and forth, I spoke last", [m(1, CL, ME), m(2, ME, CL, "Attached. Please confirm.", day=2)],
     {"await"}, [("open", "reply", "m1"), ("done", "reply", "m2"), ("open", "await", "m2")]),
    ("their thanks closes my ask, opens nothing", [m(1, ME, CL), m(2, CL, ME, "Thanks so much!\nSam", day=2)], set(),
     [("open", "await", "m1"), ("done", "await", "m2")]),
    ("my thanks closes their ask, waits for nothing", [m(1, CL, ME), m(2, ME, CL, "Thank you!", day=2)], set(),
     [("open", "reply", "m1"), ("done", "reply", "m2")]),
    ("thanks with a request is not a sign-off", [m(1, CL, ME, "Thanks. Please send the invoice by Friday")], {"reply"}, [("open", "reply", "m1")]),
    ("thanks with a question is not a sign-off", [m(1, CL, ME, "Thanks! Is Tuesday ok")], {"reply"}, [("open", "reply", "m1")]),
    ("empty text (attachment only) still needs a reply", [m(1, CL, ME, "")], {"reply"}, [("open", "reply", "m1")]),
    ("cc only: not addressed to me", [dict(m(1, CL, CL2), cc=ME)], set(), []),
    ("noreply sender is ignored", [m(1, "noreply@bank.com", ME)], set(), []),
    ("sent to myself only", [m(1, ME, ME)], set(), []),
    ("sent to a noreply address", [m(1, ME, "no-reply@portal.com")], set(), []),
    ("ignored subject (auto reply)", [m(1, CL, ME, subj="Automatic reply: away")], set(), []),
    ("their colleague answers my ask", [m(1, ME, CL), m(2, CL2, ME, "Sam is out, I will handle it. What do you need?", day=2)],
     {"reply"}, [("open", "await", "m1"), ("done", "await", "m2"), ("open", "reply", "m2")]),
    ("my FYI forward waits for nothing", [m(1, ME, CL, "FYI", subj="Fwd: HOA notice")], set(), []),
    ("their forward to me still needs a reply", [m(1, CL, ME, "See below, can you handle?", subj="FW: HOA notice")], {"reply"}, [("open", "reply", "m1")]),
    ("they chase me twice", [m(1, CL, ME), m(2, CL, ME, "Any update?", day=3)], {"reply"}, [("open", "reply", "m1"), ("nudge", "reply", "m2")]),
    ("upper-case and lists of recipients", [m(1, "Client@ACME.com", "Owner@Example.com; boss@acme.com")], {"reply"}, [("open", "reply", "m1")]),
    ("out-of-order input is sorted by time", [m(2, CL, ME, "Need one change.", day=3), m(1, ME, CL, day=1)], {"reply"},
     [("open", "await", "m1"), ("done", "await", "m2"), ("open", "reply", "m2")]),
]
CLOSING = {"Thanks!": True, "Thank you so much": True, "ok": True, "Got it, thanks!\nBest,\nSam Lee\nAcme | 555-0100": True,
           "Sounds good, see you Thursday": False, "Thanks, can you send it?": False, "Please send the invoice": False,
           "": False, "Thanks." + " x" * 120: False, "Noted.": True, "ok, will do by Friday": False, "Thanks - what time works": False}
UNIQUE = {"Sounds good.\n\nOn Mon, Dec 7, 2026 at 9:00 AM Sam <s@a.com> wrote:\n> Can you call?": "Sounds good.",
          "Yes\n-----Original Message-----\nFrom: x": "Yes", "Fine\nFrom: Sam\nSent: Monday": "Fine", "> quoted only": ""}

def run(fn_closing=R.is_closing_remark):
    bad = []
    for name, msgs, kinds, events in CASES:
        st, ev = R.followup_replay(copy.deepcopy(msgs), [ME])
        got = {k for k in ("reply", "await") if st[k]}
        if got != kinds or ev != events:
            bad.append(f"{name}: open {sorted(got)} events {ev}")
    for t, want in CLOSING.items():
        if fn_closing(t) != want:
            bad.append(f"closing {t[:30]!r}: {not want}")
    for t, want in UNIQUE.items():
        if R.unique_text(t) != want:
            bad.append(f"unique {t[:20]!r} -> {R.unique_text(t)!r}")
    return bad

fails = []
b = run()
print("cases", len(CASES) + len(CLOSING) + len(UNIQUE), "failures:", b)
if b: fails.append("rules")
# derived values
st, _ = R.followup_replay([m(1, ME, CL), m(2, ME, CL, "Any update?", day=5)], [ME])
exp = {"party": CL, "since": "2026-11-01T10:00:00Z", "count": 2, "opened_by": "m1"}
if st["await"] != exp: fails.append(f"await detail {st['await']}"); print("FAIL await detail", st["await"])
if R.followup_task_text("await", CL, " Unit 7 lease ") != "Get a reply from client@acme.com: Unit 7 lease": fails.append("text")
k = R.followup_task_key("ISS-0004", "reply")
if k != "ISS-0004|follow up: reply" or R.task_key("ISS-0004", "follow up: reply") == k: fails.append("key collision")
if R.followup_status({"reply": None, "await": {"x": 1}}, "New") != "Waiting on Customer" or \
   R.followup_status({"reply": {"x": 1}, "await": None}, "Resolved") != "Resolved": fails.append("status")

# the backfill shortcut equals the step-by-step replay on every listed case and on 3,000 random conversations
import random
rnd = random.Random(7)
TEXTS = ["Can you send it?", "Thanks!", "", "Please confirm by Friday", "ok", "Got it, thanks!\nSam", "Here is the file."]
PEOPLE = [ME, CL, CL2, "noreply@bank.com"]
def rand_conv():
    out = []
    for i in range(rnd.randint(1, 7)):
        frm = rnd.choice(PEOPLE); to = rnd.sample([p for p in PEOPLE if p != frm] + [ME], k=rnd.randint(1, 2))
        out.append({"id": "r%d" % i, "from": frm, "to": to, "sent": "2026-10-%02dT0%d:00:00Z" % (rnd.randint(1, 28), i % 10),
                    "subject": rnd.choice(["Lease", "Automatic reply: away", "Invoice", "Fwd: Invoice"]), "text": rnd.choice(TEXTS)})
    return out
def same(a, b):
    return {k: (a[k] or {}).get("since") for k in a} == {k: (b[k] or {}).get("since") for k in b} and \
           {k: (a[k] or {}).get("count") for k in a} == {k: (b[k] or {}).get("count") for k in b} and \
           {k: (a[k] or {}).get("party") for k in a} == {k: (b[k] or {}).get("party") for k in b}
def shortcut_mismatches():
    bad = []
    convs = [msgs for _, msgs, _, _ in CASES] + [rand_conv() for _ in range(3000)]
    for c in convs:
        a, b = R.followup_replay(copy.deepcopy(c), [ME])[0], R.followup_final(copy.deepcopy(c), [ME])
        if not same(a, b):
            bad.append((c, a, b))
    return bad
sm = shortcut_mismatches()
print("shortcut == replay on", len(CASES) + 3000, "conversations; mismatches:", len(sm))
if sm:
    print("first mismatch:", sm[0]); fails.append("shortcut")
_final = R.followup_final
def broken_final(msgs, me=None):  # planted: looks only at the very last message
    st = _final(msgs[-1:] if msgs else msgs, me)
    return st
R.followup_final = broken_final
caught = len(shortcut_mismatches())
R.followup_final = _final
print("planted last_message_only: caught", caught)
if not caught: fails.append("last_message_only")

# planted mutations must each break at least one case
def plant(name, patch):
    orig = {k: getattr(R, k) for k in patch}
    for k, v in patch.items(): setattr(R, k, v)
    try:
        got = run()
    finally:
        for k, v in orig.items(): setattr(R, k, v)
    print(f"planted {name}: caught {len(got)}")
    if not got: fails.append(name)
_step = R.followup_step
plant("closing_ignores_question", {"is_closing_remark": lambda t: bool(t.strip()) and len(t) < 200 and t.lower().startswith(("thank", "ok", "noted", "got"))})
plant("cc_counts_as_direct", {"addr_list": (lambda x, _o=R.addr_list: _o(x) + [ME])})
plant("no_ignore_list", {"_ignored_party": lambda a: False})
plant("empty_is_closing", {"is_closing_remark": (lambda t, _o=R.is_closing_remark: True if not (t or "").strip() else _o(t))})
plant("forwards_wait", {"_fyi_forward": lambda s: False})
plant("unique_keeps_quotes", {"unique_text": lambda b: (b or "").strip()})
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
