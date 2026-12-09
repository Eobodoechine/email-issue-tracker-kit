"""Planted controls for check_registers.py and cloud_behaviors.py: the real registers pass, and each planted fault
is reported. Run: python3 tests/test_registers.py"""
import copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import check_registers as CR
import cloud_behaviors as CB

read = lambda p: open(p, encoding="utf-8").read() if os.path.exists(p) else None
BUGS, FEAT = json.load(open("registers/bugs.json")), json.load(open("registers/features.json"))
LOG, REL = read("LIVE_TEST_LOG.md"), read("release.py")
REG, DEFS = json.load(open("registers/cloud_behaviors.json")), CB.load_defs()
fails = []
def expect(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

p, notes = CR.check(BUGS, FEAT, LOG, REL, read)
expect("real registers pass", not p)
FEAT_IP = copy.deepcopy(FEAT); FEAT_IP["features"].append({"id": "planted", "name": "planted feature", "live_rows": []})
p, notes = CR.check(BUGS, FEAT_IP, LOG, REL, read)
expect("in-progress features are listed, not failed", not p and any("planted" in n for n in notes))
p, _ = CR.check(BUGS, FEAT_IP, LOG, REL, read, strict=True)
expect("--strict fails while a feature has no live evidence", any("planted" in x for x in p))

def plant(name, edit, want, strict=False, log=LOG, rel=REL):
    b, f = copy.deepcopy(BUGS), copy.deepcopy(FEAT); edit(b, f)
    p, _ = CR.check(b, f, log, rel, read, strict)
    expect(f"plant caught: {name}", any(want in x for x in p))

plant("a live failure nobody registered", lambda b, f: b["bugs"].pop(), "no bug in registers/bugs.json cites it")
plant("a check whose marker is gone", lambda b, f: b["bugs"][3]["caught_by"][0].update(marker="def no_such_test"), "not found in")
plant("a check file that does not exist", lambda b, f: b["bugs"][3]["caught_by"][0].update(file="tests/test_gone.py"), "does not exist")
plant("a bug with no check", lambda b, f: b["bugs"][6].update(caught_by=[]), "no check catches")
plant("a cloud case that does not exist", lambda b, f: b["bugs"][4]["caught_by"][3].update(case="ZZ9"), "is not in registers/cloud_behaviors.json")
plant("a check no release gate runs", lambda b, f: None, "is not run by any release gate", rel=REL.replace("tests/test_bug_classes.py", "tests/x.py"))
plant("a feature citing a row that did not pass", lambda b, f: f["features"][0]["live_rows"].append(6), "does not say PASS")
plant("a pass rule the row does not meet", lambda b, f: [x for x in f["features"] if x["id"] == "ledger-checker"][0].update(pass_pattern=r"controls 99/99"), "does not say")
plant("a feature citing a missing row", lambda b, f: f["features"][0]["live_rows"].append(999), "is not in LIVE_TEST_LOG.md")
plant("a new live failure row", lambda b, f: None, "row 31", log=LOG + "\n| 31 | New thing | FAIL, now fixed | x |\n")

# cloud-behaviour register gate
p, un, _ = CB.gate(REG, DEFS)
expect("cloud register passes (no missing function, no disagreement)", not p)
r = copy.deepcopy(REG); r["cases"] = [c for c in r["cases"] if c["fn"] != "replace"]
expect("plant caught: a used function with no case", any("replace" in x for x in CB.gate(r, DEFS)[0]))
r = copy.deepcopy(REG); next(c for c in r["cases"] if c["id"] == "TK1")["cloud"] = {"ok": "x"}
expect("plant caught: the cloud disagrees with expr_eval", any(x.startswith("TK1") for x in CB.gate(r, DEFS)[0]))
r = copy.deepcopy(REG); next(c for c in r["cases"] if c["id"] == "SU2")["cloud"] = {"ok": ""}
expect("plant caught: the cloud succeeds where expr_eval fails", any(x.startswith("SU2") for x in CB.gate(r, DEFS)[0]))
r = copy.deepcopy(REG); r["cases"].append(dict(r["cases"][0]))
expect("plant caught: duplicate case id", any("duplicate" in x for x in CB.gate(r, DEFS)[0]))
d = copy.deepcopy(DEFS); d[0]["actions"]["Zz"] = {"type": "Compose", "inputs": "@uriHost('https://a.b')", "runAfter": {}}
expect("plant caught: the generator starts using an unlisted function", any("urihost" in x for x in CB.gate(REG, d)[0]))
rec = copy.deepcopy(REG); CB_REG = CB.REG
for c in rec["cases"]:
    if c["id"] in ("R1", "R3", "I3", "T1"):
        c.pop("cloud", None); c.pop("evidence", None)
try:
    CB.REG = "/tmp/_reg_test.json"
    CB.record(rec, {"R1": {"s": "Succeeded", "o": "xAx"}, "R3": {"s": "Failed", "e": "bad"}, "I3": {"s": "Rejected", "e": "save"}, "T1": {"s": "Skipped"}}, "test")
finally:
    CB.REG = CB_REG
got = {c["id"]: c.get("cloud") for c in rec["cases"] if c["id"] in ("R1", "R3", "I3", "T1")}
expect("record maps Succeeded/Failed/Rejected and leaves Skipped unanswered",
       got == {"R1": {"ok": "xAx"}, "R3": {"error": "bad"}, "I3": {"error": "save"}, "T1": None})

print("FAIL" if fails else "PASS all register controls"); sys.exit(1 if fails else 0)
