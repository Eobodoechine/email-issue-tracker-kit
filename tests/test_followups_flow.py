"""Parity: flow 1's follow-up expressions (FU_t .. FU_closing, FU_direct, task title and key) are run with
expr_eval against rules.py on a corpus plus 4,000 random texts. Planted mutations must be caught.
Run: python3 tests/test_followups_flow.py"""
import copy, json, os, random, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import expr_eval as X, rules as R

DEF = json.load(open(os.environ.get("EIT_OUT", "out") + "/process_email.clientdata.json"))["properties"]["definition"]
def walk(acts):
    for n, a in acts.items():
        yield n, a
        if isinstance(a.get("actions"), dict): yield from walk(a["actions"])
        if isinstance(a.get("else"), dict): yield from walk(a["else"].get("actions", {}))
ME = R.my_addresses()
rnd = random.Random(11)
WORDS = ["thanks", "Thank", "you", "so", "much", "ok", "OK", "please", "send", "can", "you", "invoice", "Friday", "noted",
         "great", "by", "when", "got", "it", "Sam", "Lee", "a", "lot", "again", "Best", "regards"]
PUN = [" ", " ", " ", "  ", ", ", "! ", ". ", "\n", "\r\n", "\n\n", " - ", "?", " :) ", "\t", "'", "\""]
def rand_text():
    if rnd.random() < 0.05: return ""
    out = []
    for _ in range(rnd.randint(1, 14)):
        out.append(rnd.choice(WORDS)); out.append(rnd.choice(PUN))
    t = "".join(out)
    if rnd.random() < 0.05: t = t * 20
    return t
CORPUS = ["Thanks!", "Thank you so much", "ok", "Got it, thanks!\nBest,\nSam Lee\nAcme | 555-0100", "Sounds good, see you Thursday",
          "Thanks, can you send it?", "Please send the invoice", "", "   ", "Noted.", "ok, will do by Friday", "Thanks - what time works",
          "Thanks!!!\r\n\r\nSam", "  thanks   so    much  ", "THANKS", "thanks;\tok", "Thanks a lot again", "ok ok ok", "Thank you, Sam"]
TEXTS = CORPUS + [rand_text() for _ in range(4000)]
_me = ME[0]
TOS = [_me, _me.upper() + "; boss@acme.com", "boss@acme.com", "", "co" + _me, "a@x.com," + _me, " " + _me + " ;", _me + ".evil"]

def flow_closing(defn, text):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {}, "body": {"FU_body": {"uniqueBody": {"content": text}}}, "variables": {}, "actions": {}, "trigger": {}}
    for n in ("FU_t", "FU_pad", "FU_first", "FU_closing"):
        ctx["outputs"][n] = X.render(acts[n]["inputs"], ctx)
    return ctx["outputs"]["FU_closing"]

def flow_direct(defn, to):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {"Msg": {"to": to}}, "body": {}, "variables": {}, "actions": {}, "trigger": {}}
    return X.render(acts["FU_direct"]["inputs"], ctx)

def mismatches(defn):
    bad = []
    for t in TEXTS:
        try:
            g = flow_closing(defn, t)
        except X.ExprError as e:
            bad.append(f"ACTION FAILS on {t[:30]!r}: {str(e)[:80]}"); continue
        if g != R.is_closing_remark(t):
            bad.append(f"closing {t[:40]!r}: flow {g} rules {R.is_closing_remark(t)}")
    for to in TOS:
        want = any(a in ME for a in R.addr_list(to))
        if flow_direct(defn, to) != want:
            bad.append(f"direct {to!r}: flow {flow_direct(defn, to)} rules {want}")
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {"Msg": {"from": "client@acme.com", "subject": "  Unit 7 lease "}}, "variables": {"IssueKey": "ISS-0042"},
           "body": {}, "actions": {}, "trigger": {}}
    title = X.render(acts["FUr_create"]["inputs"]["parameters"]["item/Title"], ctx)
    if title != R.followup_task_text("reply", "client@acme.com", "  Unit 7 lease "):
        bad.append(f"title {title!r}")
    key = X.render(acts["FUr_create"]["inputs"]["parameters"]["item/TextKey"], ctx)
    if key != R.followup_task_key("ISS-0042", "reply"):
        bad.append(f"key {key!r}")
    ctx["outputs"]["Msg"]["subject"] = None
    if X.render(acts["FUr_create"]["inputs"]["parameters"]["item/Title"], ctx) != R.followup_task_text("reply", "client@acme.com", None):
        bad.append("title with no subject")
    return bad

DEF4 = json.load(open(os.environ.get("EIT_OUT", "out") + "/process_sent.clientdata.json"))["properties"]["definition"]
SENT_TO = ["client@acme.com", ME[0].upper(), "", "noreply@portal.com", ME[0] + "; Client@Acme.com",
           "a@x.com, b@y.com", " ; client@acme.com"]
SENT_SUBJ = ["Unit 7 lease", "Fwd: HOA notice", "FW: invoice", "Automatic reply: away", "Re: Unit 7", "", "Invitation: call"]
SENT_TXT = ["Can you send the lease?", "Thanks!", "", "Please confirm", "ok", "Here it is."]

def flow4_await(defn, to, subject, text):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {"Msg": {"to": to, "subject": subject, "from": ME[0]}}, "body": {"FU_body": {"uniqueBody": {"content": text}}},
           "variables": {}, "actions": {}, "trigger": {}}
    for n in ("FU_t", "FU_pad", "FU_first", "FU_closing"):
        ctx["outputs"][n] = X.render(acts[n]["inputs"], ctx)
    src = X.render(acts["FU_parties"]["inputs"]["from"], ctx)
    ctx["body"]["FU_parties"] = [i for i in src if X.render(acts["FU_parties"]["inputs"]["where"], dict(ctx, item=i))]
    ctx["outputs"]["FU_party"] = X.render(acts["FU_party"]["inputs"], ctx)
    return X.render(acts["FU_await"]["inputs"], ctx), ctx["outputs"]["FU_party"]

def mismatches4(defn):
    bad = []
    for to in SENT_TO:
        for subj in SENT_SUBJ:
            for t in SENT_TXT:
                got, party = flow4_await(defn, to, subj, t)
                want = R.followup_candidate({"from": ME[0], "to": to, "subject": subj, "text": t}, ME) == "await"
                if got != want or (want and party != R._party(R.addr_list(to), ME)):
                    bad.append(f"sent to={to!r} subj={subj!r} text={t!r}: flow {got}/{party} rules {want}")
    return bad

def signoff_mismatches(defn):
    acts = dict(walk(defn["actions"])); e = acts["FU_signoff_status"]["inputs"]["parameters"]["item/Status/Value"]; bad = []
    for cur in ("New", "Waiting on Internal", "Waiting on Customer", "In Progress", "Resolved", "Closed", None):
        got = X.render(e, {"outputs": {"Decide": {"status": cur}}, "body": {}, "variables": {}, "actions": {}, "trigger": {}})
        if got != R.signoff_status(cur or ""):
            bad.append(f"signoff status from {cur}: {got}")
    return bad

fails = []
so = signoff_mismatches(DEF)
print("sign-off status mismatches:", so)
if so: fails.append("signoff status")
m4 = mismatches4(DEF4)
print("sent-email parity on", len(SENT_TO) * len(SENT_SUBJ) * len(SENT_TXT), "cases; mismatches:", m4[:4])
if m4: fails.append("sent parity")
for name, act, old, new in [("forward_waits", "FU_await", "startsWith(toLower(trim(coalesce(outputs('Msg')?['subject'],''))),'fwd:')", "false"),
                            ("self_is_party", "FU_parties", "not(contains(", "or(true,contains(")]:
    d = copy.deepcopy(DEF4); acts4 = dict(walk(d["actions"]))
    b = json.dumps(acts4[act]["inputs"]); a = b.replace(json.dumps(old)[1:-1], json.dumps(new)[1:-1], 1)
    assert a != b, name
    acts4[act]["inputs"] = json.loads(a)
    c = len(mismatches4(d)); print(f"planted {name}: caught {c}")
    if not c: fails.append(name)
m = mismatches(DEF)
print("parity on", len(TEXTS), "texts,", len(TOS), "To lines; mismatches:", m[:5])
if m: fails.append("parity")

def mutate(name, action, old, new, count=1):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"]))
    before = json.dumps(acts[action]["inputs"]); after_ = before.replace(json.dumps(old)[1:-1], json.dumps(new)[1:-1], count)
    assert after_ != before, f"mutation {name} did not apply"
    acts[action]["inputs"] = json.loads(after_)
    got = mismatches(d)
    print(f"planted {name}: caught {len(got)}")
    if not got: fails.append(name)

mutate("question_allowed", "FU_closing", "not(contains(outputs('FU_t'),'?')),", "")
mutate("no_collapse_in_request_check", "FU_pad", "'  ',' ')", "'  ','  ')", count=-1)
mutate("whole_text_not_first_line", "FU_first", "first(split(outputs('FU_t'),decodeUriComponent('%0A')))", "outputs('FU_t')")
mutate("no_request_check", "FU_closing", "contains(outputs('FU_pad'),' please ')", "false")
mutate("direct_substring", "FU_direct", "not(empty(intersection(", "not(empty(createArray(")
mutate("length_cap_off", "FU_closing", "lessOrEquals(length(outputs('FU_t')),200)", "lessOrEquals(length(outputs('FU_t')),20000)")
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
