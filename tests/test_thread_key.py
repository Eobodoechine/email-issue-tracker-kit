"""Parity: the flow's real thread-key composes (run by expr_eval) == rules.thread_key, on a table of subjects.
Plus planted mutations of the flow expressions, each of which must be caught."""
import re, copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import expr_eval as X, rules

DEF = json.load(open("out/process_email.clientdata.json"))["properties"]["definition"]
SUBJECTS = [
    "Re: Garage door repair quote", "RE: RE: RE: RE: RE: deep thread subject", "FW: RE: Fwd:   Roof  leak in unit 7",
    "Re: hi", "", "   ", "Re: Payoff statement [ISS-0002]", "[ISS-12] Kitchen sink", "Re: [ISS-0007 broken tag",
    "[ISS-1' or ID gt '0] WP1 smoke C injection", "fwd:fw:re:no spaces between prefixes", "Re:Reply-to: not a prefix",
    "Closing date — Maple (final)", "Ré: accented prefix is not stripped", "re: " + "x" * 300,
    "Re:  Two   spaces    four", "Re: 1234567", "Re: 12345678", "[ISS-0009] [ISS-0010] two tags",
    "Answer: re: not leading", "FW: Fwd: Re: Fw: RE: five prefixes then text",
    # Live probe 2026-12-09: substring() fails when start >= length. These reach the end of the text exactly.
    "RE:", "re:", "Fwd:", "fw: re:", "Roof leak in unit 7 [ISS-9999]", "[ISS-1]", "Re: [ISS-0003]", "x]",
]

def walk(acts):
    for n, a in acts.items():
        yield n, a
        for k in ("actions",):
            if isinstance(a.get(k), dict): yield from walk(a[k])
        if isinstance(a.get("else"), dict): yield from walk(a["else"].get("actions", {}))

def flow_key(defn, subject):
    acts = dict(walk(defn["actions"]))
    names = [n for n in acts if n.startswith(("Subj_", "Tag_at", "Tag_end"))] + ["Thread_key"]
    ctx = {"outputs": {"Msg": {"subject": subject}}, "body": {}, "variables": {}, "actions": {}, "trigger": {}}
    for n in names:
        ctx["outputs"][n] = X.render(acts[n]["inputs"], ctx)
    return ctx["outputs"]["Thread_key"]

def safe_key(defn, s):
    try:
        return flow_key(defn, s)
    except X.ExprError as e:  # the action would FAIL on the platform: that is a mismatch, never a pass
        return "ACTION FAILS: " + str(e)[:80]

def mismatches(defn):
    return [s for s in SUBJECTS if safe_key(defn, s) != rules.thread_key(s)]

fails = []
m = mismatches(DEF)
print("parity on", len(SUBJECTS), "subjects; mismatches:", m)
if m: fails.append("parity")

def mutate(name, fn):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"])); fn(acts)
    got = mismatches(d)
    print(f"planted {name}: caught {len(got)} subject(s)")
    if not got: fails.append(name)

mutate("min_chars_0", lambda a: a["Thread_key"].__setitem__("inputs", a["Thread_key"]["inputs"].replace("less(length(outputs('Subj_ws')),8)", "less(length(outputs('Subj_ws')),0)")))
mutate("one_pass_only", lambda a: [a[f"Subj_p{k}"].__setitem__("inputs", f"@outputs('Subj_p{k-1}')") for k in (2, 3, 4)])
mutate("no_untag", lambda a: a["Subj_untag"].__setitem__("inputs", "@outputs('Subj_l')"))
mutate("no_lowercase", lambda a: a["Subj_l"].__setitem__("inputs", a["Subj_l"]["inputs"].replace("toLower(", "string(")))
mutate("no_space_collapse", lambda a: a["Subj_ws"].__setitem__("inputs", "@outputs('Subj_p4')"))
# The pre-fix expressions (unguarded "rest of the text" reads) must be caught: they fail live on "RE:" and "... [ISS-9999]".
SL = "outputs('Subj_l')"
def unguard_rest(t):
    for i in ("outputs('Tag_at')", "add(outputs('Tag_at'),add(outputs('Tag_end'),1))"):
        old = f"substring({SL},{i},sub(length({SL}),{i}))"
        t = t.replace(f"if(less({i},length({SL})),{old},'')", old)
    return t
def unguard_prefix(t, k):
    x = "trim(outputs('Subj_untag'))" if k == 1 else f"outputs('Subj_p{k-1}')"
    for pre in ("re:", "fwd:", "fw:"):
        n = len(pre); old = f"substring({x},{n},sub(length({x}),{n}))"
        t = t.replace(f"trim(if(greater(length({x}),{n}),{old},''))", f"trim({old})")
    return t
def plant(acts, names, fn):
    for nm in names:
        before = acts[nm]["inputs"]; acts[nm]["inputs"] = fn(before, nm)
        assert acts[nm]["inputs"] != before, "mutation did not apply to " + nm
mutate("unguarded_tag_rest", lambda a: plant(a, ("Tag_end", "Subj_untag"), lambda t, nm: unguard_rest(t)))
mutate("unguarded_prefix_strip", lambda a: plant(a, [f"Subj_p{k}" for k in (1, 2, 3, 4)], lambda t, nm: unguard_prefix(t, int(nm[-1]))))
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
