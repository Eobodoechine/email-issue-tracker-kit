"""Parity: the backfill flow's per-conversation expressions (BF_m1 .. BF_cands) are run with expr_eval on random
Graph-shaped conversations and compared with rules.backfill_conversation (itself proved equal to replaying every
message). Planted mutations must be caught. Run: python3 tests/test_backfill_flow.py"""
import copy, json, os, random, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import expr_eval as X, rules as R

DEF = json.load(open(os.environ.get("EIT_OUT", "out") + "/backfill.clientdata.json"))["properties"]["definition"]
def walk(acts):
    for n, a in acts.items():
        yield n, a
        if isinstance(a.get("actions"), dict): yield from walk(a["actions"])
        if isinstance(a.get("else"), dict): yield from walk(a["else"].get("actions", {}))
ME = R.my_addresses()[0]
SKIP = ["F-DRAFTS", "F-DELETED", "F-JUNK"]
rnd = random.Random(5)
PEOPLE = [ME, ME.upper(), "client@acme.com", "boss@acme.com", "noreply@bank.com"]
TEXTS = ["Can you send it?", "Thanks!", "", "Please confirm by Friday", "ok", "Got it, thanks!\r\nSam", "Here is the file.",
         "Thanks a lot again", "Sounds good, see you Thursday"]
SUBJ = ["Lease", "Automatic reply: away", "Invoice", "Fwd: Invoice", "FW: HOA", "Re: Lease"]
def gm(i, frm, to, text, subj, draft=False, folder="F-INBOX"):
    return {"id": "g%d" % i, "conversationId": "c1", "from": {"emailAddress": {"address": frm}},
            "toRecipients": [{"emailAddress": {"name": "x", "address": a}} for a in to],
            "receivedDateTime": "2026-%02d-%02dT10:00:00Z" % (1 + i // 28, 1 + i % 28), "subject": subj,
            "uniqueBody": {"contentType": "text", "content": text}, "isDraft": draft, "parentFolderId": folder}
def rand_conv():
    out = []
    for i in range(rnd.randint(1, 8)):
        frm = rnd.choice(PEOPLE)
        to = [rnd.choice(PEOPLE + ["x1@y.com", "x2@y.com"]) for _ in range(rnd.randint(0, 7))] if rnd.random() < 0.9 else []
        out.append(gm(i, frm, to, rnd.choice(TEXTS), rnd.choice(SUBJ), draft=rnd.random() < 0.08,
                      folder=rnd.choice(["F-INBOX", "F-SENT", "F-INBOX", "F-DELETED", "F-JUNK"]) if rnd.random() < 0.2 else "F-INBOX"))
    if rnd.random() < 0.05:
        out = []
    return out
FIXED = [
    [gm(0, "client@acme.com", [ME], "Can you send the lease?", "Lease")],
    [gm(0, ME, ["client@acme.com"], "Here is the lease. Please sign.", "Lease"), gm(1, ME, ["client@acme.com"], "Any update?", "Re: Lease")],
    [gm(0, ME, ["a@x.com", "b@x.com", "c@x.com", "d@x.com", "e@x.com", "client@acme.com"], "Please confirm", "Lease")],  # 6th To is not read
    [gm(0, "client@acme.com", [ME], "Need it", "Lease"), gm(1, ME, ["client@acme.com"], "Thanks!", "Lease")],
]

def flow_state(defn, conv):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {"BF_skip_folders": SKIP}, "body": {"BF_get": {"value": conv}}, "variables": {}, "actions": {}, "trigger": {}}
    src = X.render(acts["BF_m1"]["inputs"]["from"], ctx)
    ctx["body"]["BF_m1"] = [i for i in src if X.render(acts["BF_m1"]["inputs"]["where"], dict(ctx, item=i))]
    prev = "BF_m1"
    for n in ("BF_m2", "BF_m3", "BF_m4", "BF_m5", "BF_sides_sel"):
        ctx["body"][n] = [X.render(acts[n]["inputs"]["select"], dict(ctx, item=i)) for i in ctx["body"][prev]]
        prev = n if n != "BF_sides_sel" else prev
    for n in ("BF_sides", "BF_last_mine", "BF_kind", "BF_trailing"):
        ctx["outputs"][n] = X.render(acts[n]["inputs"], ctx)
    ctx["body"]["BF_cands"] = [i for i in ctx["outputs"]["BF_trailing"]
                               if X.render(acts["BF_cands"]["inputs"]["where"], dict(ctx, item=i))]
    c = ctx["body"]["BF_cands"]
    if not c:
        return {"reply": None, "await": None}
    first = c[0]; mine = ctx["outputs"]["BF_last_mine"]
    st = {"party": first["party"] if mine else first["from"], "since": first["sent"], "count": len(c)}
    return {"reply": None if mine else st, "await": st if mine else None}

def strip(st):
    return {k: (None if st[k] is None else {x: st[k][x] for x in ("party", "since", "count")}) for k in ("reply", "await")}

def mismatches(defn):
    bad = []
    for conv in FIXED + [rand_conv() for _ in range(2500)]:
        try:
            got = flow_state(defn, copy.deepcopy(conv))
        except X.ExprError as e:
            bad.append(f"ACTION FAILS: {str(e)[:100]}"); continue
        want = strip(R.backfill_conversation(copy.deepcopy(conv), SKIP, [R.my_addresses()[0]] + R.my_addresses()))
        if got != want:
            bad.append((conv, got, want))
    return bad

def task_mismatches(defn):
    acts = dict(walk(defn["actions"])); p = acts["BF_task"]["inputs"]["parameters"]; bad = []
    for mine in (True, False):
        first = {"party": "client@acme.com", "from": "boss@acme.com", "subject": "  Unit 7 HOA ", "sent": "2026-01-01T00:00:00Z"}
        ctx = {"outputs": {"BF_last_mine": mine}, "body": {"BF_cands": [first]}, "variables": {"IssueKey": "ISS-0009"},
               "actions": {}, "trigger": {}, "items": {"BF_each": "conv-1"}}
        kind = "await" if mine else "reply"
        if X.render(p["item/Title"], ctx) != R.followup_task_text(kind, first["party"] if mine else first["from"], first["subject"]):
            bad.append(f"title {kind}: {X.render(p['item/Title'], ctx)!r}")
        if X.render(p["item/TextKey"], ctx) != R.followup_task_key("ISS-0009", kind):
            bad.append(f"key {kind}: {X.render(p['item/TextKey'], ctx)!r}")
        if X.render(p["item/TaskOwner"], ctx) != ("them" if mine else "us"):
            bad.append(f"owner {kind}")
    return bad

fails = []
tm = task_mismatches(DEF)
print("backfill task title/key/owner mismatches:", tm)
if tm: fails.append("task fields")
rnd.seed(5)
m = mismatches(DEF)
print("backfill parity on", len(FIXED) + 2500, "conversations; mismatches:", len(m))
if m:
    print("first:", json.dumps(m[0], default=str)[:1500]); fails.append("parity")

def mutate(name, action, field, old, new):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"]))
    if not field:  # the inputs are the expression itself
        before = acts[action]["inputs"]; acts[action]["inputs"] = before.replace(old, new, 1)
        assert acts[action]["inputs"] != before, name
    else:
        node = acts[action]["inputs"]
        for k in field[:-1]: node = node[k]
        before = node[field[-1]]; node[field[-1]] = before.replace(old, new, 1)
        assert node[field[-1]] != before, name
    rnd.seed(5)
    c = len(mismatches(d)); print(f"planted {name}: caught {c}")
    if not c: fails.append(name)
mutate("drafts_count", "BF_m1", ["where"], "not(equals(item()?['isDraft'],true))", "true")
def setexpr(name, action, field, value):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"]))
    if field:
        acts[action]["inputs"][field[0]][field[1]] = value
    else:
        acts[action]["inputs"] = value
    X.render(value if isinstance(value, str) else "@''", {"outputs": {}, "body": {"BF_m5": []}, "variables": {}, "actions": {}, "trigger": {}, "item": {}})
    rnd.seed(5)
    got = mismatches(d)
    real = [g for g in got if not (isinstance(g, str) and g.startswith("ACTION FAILS"))]
    print(f"planted {name}: caught {len(real)} (expression still valid)")
    if not real: fails.append(name)
setexpr("whole_conversation", "BF_trailing", [], "@body('BF_m5')")
import re as _re
_d = dict(walk(DEF["actions"]))["BF_m4"]["inputs"]["select"]["direct"]
setexpr("first_to_only", "BF_m4", ["select", "direct"], "@" + _re.search(r"contains\(createArray\([^)]*\),item\(\)\?\['a0'\]\)", _d).group(0))
mutate("sixth_recipient", "BF_m2", ["select", "a4"], "?[4]", "?[5]")
mutate("closing_ignored", "BF_m5", ["select", "cand"], "item()?['closing']", "false")
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
