"""Parity: flow 1's client-list expressions (Client_match, Client, Decide priority/category) and context-sheet
expressions (Context_lines, Context_text, Context_block) are run with expr_eval against rules.py on random data.
Planted mutations must be caught. Run: python3 tests/test_context_flow.py"""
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
rnd = random.Random(3)
DOMS = ["acme.example.com", "Acme.Example.com", "beta.example.com", "mail.acme.example.com", "gamma.example.com", ""]
PRIS = ["Urgent", "high", " Low ", "medium", "", "super", None]
CATS = ["Key client", "", "  Vendor  ", None, "x" * 80]
def rand_client(i):
    ds = rnd.sample(["acme.example.com", "@beta.example.com", " Gamma.example.com", "delta.example.com", "xacme.example.com", ""], k=rnd.randint(0, 3))
    sep = rnd.choice([";", "; ", ",", " , "])
    return {"ID": i, "Title": "C%d" % i, "Domains": sep.join(ds) if rnd.random() < 0.95 else None,
            "Priority": rnd.choice(PRIS), "Category": rnd.choice(CATS), "Active": True}
CAT_NAMES = [n for n, _ in R.CONFIG["category_words"]]

def flow_decide(defn, frm, clients, high, existing):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {"Msg": {"from": frm, "subject": "s", "id": "m1"}, "Issue_rows": [existing] if existing else []},
           "body": {"Client_rows": {"value": clients}, "High_hits": ["urgent"] if high else []},
           "variables": {}, "actions": {}, "trigger": {}}
    for n in CAT_NAMES:
        ctx["body"][f"Cat_{n}_hits"] = []
    src = X.render(acts["Client_match"]["inputs"]["from"], ctx)
    ctx["body"]["Client_match"] = [c for c in src if X.render(acts["Client_match"]["inputs"]["where"], dict(ctx, item=c))]
    ctx["outputs"]["Client"] = X.render(acts["Client"]["inputs"], ctx)
    d = acts["Decide"]["inputs"]
    return X.render(d["priority"], ctx), X.render(d["category"], ctx)

def mismatches(defn, n=3000):
    rnd.seed(3); bad = []
    for _ in range(n):
        clients = [rand_client(i) for i in range(rnd.randint(0, 4))]
        frm = rnd.choice(["sam", "Bob", ""]) + "@" + rnd.choice(DOMS) if rnd.random() < 0.95 else rnd.choice(["no-at-sign", ""])
        high = rnd.random() < 0.3
        existing = None
        if rnd.random() < 0.4:
            existing = {"IssueKey": "ISS-1", "Priority": {"Value": rnd.choice(["Low", "Medium", "High", "Urgent"])},
                        "Category": rnd.choice(["Billing", "", None])}
        try:
            pri, cat = flow_decide(defn, frm, clients, high, existing)
        except X.ExprError as e:
            bad.append(f"ACTION FAILS {str(e)[:80]}"); continue
        ex = None if existing is None else {"Priority": existing["Priority"]["Value"], "Category": existing["Category"]}
        hay = "urgent" if high else "hello"
        c = R.client_for(frm, clients)
        want = (R.decide_priority(hay, ex, c), R.decide_category(hay, ex, c))
        if (pri, cat) != want:
            bad.append((frm, clients, high, existing, (pri, cat), want))
    return bad

def flow_context(defn, rows):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {}, "body": {"Context_rows": {"value": rows}}, "variables": {}, "actions": {}, "trigger": {}}
    ctx["body"]["Context_lines"] = [X.render(acts["Context_lines"]["inputs"]["select"], dict(ctx, item=r)) for r in rows]
    ctx["outputs"]["Context_text"] = X.render(acts["Context_text"]["inputs"], ctx)
    return X.render(acts["Context_block"]["inputs"], ctx)

def ctx_mismatches(defn, n=800):
    rnd.seed(4); bad = []
    for _ in range(n):
        rows = [{"Title": rnd.choice(["About me", "Reply style", "", None]),
                 "Body": rnd.choice(["I run ops.\nSign as Sam.", "", None, "long " * rnd.randint(1, 1200)])} for _ in range(rnd.randint(0, 5))]
        got = flow_context(defn, rows)
        if got != R.context_block(rows):
            bad.append((rows, got[:80], R.context_block(rows)[:80]))
    return bad

fails = []
m = mismatches(DEF); print("client/decide parity on 3000 cases; mismatches:", len(m), m[:1])
if m: fails.append("clients")
cm = ctx_mismatches(DEF); print("context parity on 800 cases; mismatches:", len(cm))
if cm: fails.append("context")

# ---- sign-off by code (rules.signoff_text + rules.apply_signoff) vs Signoff_text + Draft_text
SIGN_TITLES = ["Sign-off", "sign-off", "SIGN-OFF", " Sign-off", "Signoff", "Reply style"]
SIGN_BODIES = ["Cheers, Sam", "  Best,\nAde  ", "", None, "x" * 260, "Thanks \U0001F600"]
DRAFTS = ["Hi Ade,\n\nWill do.\n\nBest regards,", "Hi,\n\nOk.\n\nbest regards,", "Hi,\n\nOk.\n\nBest regards", "Best regards,",
          "Hi \U0001F600,\n\nSure.\n\nBest regards,", "Thanks,", "Hi,\nBest regards, Sam"]
def flow_signoff(defn, rows, draft):
    acts = dict(walk(defn["actions"]))
    hit = [r for r in rows if r.get("Active") and (r.get("Title") or "").lower() == "sign-off"][:1]  # SharePoint: Active eq 1 and Title eq 'Sign-off', top 1
    ctx = {"outputs": {"AI_guarded": {"draft_reply": draft}}, "body": {"Signoff_row": {"value": hit}}, "variables": {}, "actions": {}}
    ctx["outputs"]["Signoff_text"] = X.render(acts["Signoff_text"]["inputs"], ctx)
    return X.render(acts["Draft_text"]["inputs"], ctx)
def signoff_mismatches(defn, n=1500):
    r2 = random.Random(9); bad = []
    for _ in range(n):
        rows = [{"Title": r2.choice(SIGN_TITLES), "Body": r2.choice(SIGN_BODIES), "Active": r2.random() < 0.8} for _ in range(r2.randint(0, 3))]
        draft = r2.choice(DRAFTS)
        try:
            got = flow_signoff(defn, rows, draft)
        except X.ExprError as e:
            got = "ACTION FAILS " + str(e)[:80]
        want = R.apply_signoff(draft, R.signoff_text(rows))
        if got != want:
            bad.append((rows, draft, got, want))
    return bad
b = signoff_mismatches(DEF)
print(f"sign-off parity: {1500 - len(b)}/1500 agree")
if b: print("  first mismatch:", repr(b[0])[:400]); fails.append("signoff_parity")
e2e = flow_signoff(DEF, [{"Title": "Sign-off", "Body": "Cheers, Sam (tracker test)", "Active": True}], "Hi Ade,\n\nWill do.\n\nBest regards,")
if e2e != "Hi Ade,\n\nWill do.\n\nCheers, Sam (tracker test)":
    fails.append("signoff_example"); print("  example got", repr(e2e))

def plant(name, action, path, old, new, fn, count=1):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"])); node = acts[action]["inputs"]
    for k in path[:-1]: node = node[k]
    before = node[path[-1]] if path else node
    after_ = before.replace(old, new, count)
    assert after_ != before, name
    if path: node[path[-1]] = after_
    else: acts[action]["inputs"] = after_
    got = fn(d); c = len([g for g in got if not (isinstance(g, str) and g.startswith("ACTION FAILS"))])
    print(f"planted {name}: caught {c} (valid expression)")
    if not c: fails.append(name)
plant("floor_can_lower", "Decide", ["priority"], "greater(if(equals(toLower(if(", "less(if(equals(toLower(if(", lambda d: mismatches(d, 1500))
plant("substring_domain_match", "Client_match", ["where"],
      "contains(split(replace(replace(replace(toLower(coalesce(item()?['Domains'],'')),' ',''),',',';'),'@',''),';'),",
      "contains(toLower(coalesce(item()?['Domains'],'')),", lambda d: mismatches(d, 1500))
plant("client_cat_over_existing", "Decide", ["category"], "if(and(not(empty(outputs('Issue_rows'))),", "if(and(false,", lambda d: mismatches(d, 1500))
plant("no_context_cap", "Context_text", [], ",4000)", ",40000)", lambda d: ctx_mismatches(d, 400))
plant("context_without_header", "Context_block", [], "concat('[Context about", "concat('[About", lambda d: ctx_mismatches(d, 400))
for name, old, new in (("signoff_keeps_closing", "if(endsWith(outputs('AI_guarded')?['draft_reply'],'Best regards,')", "if(false"),
                       ("signoff_no_blank_line", "decodeUriComponent('%0A'),decodeUriComponent('%0A'),outputs('Signoff_text')", "decodeUriComponent('%0A'),outputs('Signoff_text')"),
                       ("signoff_ignored", "@if(empty(outputs('Signoff_text'))", "@if(true")):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"])); before = acts["Draft_text"]["inputs"]
    assert old in before, name
    acts["Draft_text"]["inputs"] = before.replace(old, new, 1)
    c = len(signoff_mismatches(d, 600)); print(f"planted {name}: caught {c}")
    if not c: fails.append(name)
d = copy.deepcopy(DEF); acts = dict(walk(d["actions"])); acts["Signoff_text"]["inputs"] = acts["Signoff_text"]["inputs"].replace(",200)", ",2000)")
c = len(signoff_mismatches(d, 600)); print(f"planted signoff_no_cap: caught {c}")
if not c: fails.append("signoff_no_cap")
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
