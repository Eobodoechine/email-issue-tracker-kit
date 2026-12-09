"""Parity: flow 1's attachment plan (Att_base -> Att_plan -> Att_todo -> take), the per-attachment result and the
audit-row Handling are run with the real expressions from out/process_email.clientdata.json and compared with
rules.py. Planted mutations must be caught. Run: python3 tests/test_attachment_plan.py"""
import copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import expr_eval as X, rules

DEF = json.load(open("out/process_email.clientdata.json"))["properties"]["definition"]
A = rules.VOCAB["attachments"]
F, I, R = "#microsoft.graph.fileAttachment", "#microsoft.graph.itemAttachment", "#microsoft.graph.referenceAttachment"
def f(name, size, inline=False, t=F, i=None): return {"@odata.type": t, "id": i or ("id-" + name), "name": name, "size": size, "isInline": inline}
CASES = {
    "mixed": [f("Quote.PDF", 90000), f("image001.png", 5000, True), f("photo.jpg", 400000), f("notes.txt", 300),
              f("Lease.docx", 36000), f("ledger.xlsx", 2500000), f("big.pdf", A["max_bytes"] + 1), f("setup.exe", 9000),
              f("Re: roof quote", 40000, t=I), f("Deck.pptx", 0, t=R), f("NOEXT", 100), f("archive.tar.gz", 5000)],
    "same names": [f("image.png", 60000, i="a"), f("image.png", 60000, i="b"), f("image.png", 900, i="c")],
    "over limit": [f("p%d.pdf" % k, 50000) for k in range(A["max_per_email"] + 3)],
    "edges": [f("inline_big.png", 900000, True), f("exact_max.pdf", A["max_bytes"]), f("small.bmp", A["small_image_bytes"] - 1), f("edge.bmp", A["small_image_bytes"]),
              f("conv_edge.docx", A["max_bytes_convert"]), f("conv_over.docx", A["max_bytes_convert"] + 1),
              f("big item", A["max_bytes_convert"] + 1, t=I), f("odd", 10, t="#microsoft.graph.somethingNew"),
              {"@odata.type": F, "id": "nosize", "name": "nosize.csv"}, {"@odata.type": F, "id": "noname", "size": 10}],
    "empty": [],
}

def walk(acts):
    for n, a in acts.items():
        yield n, a
        if isinstance(a.get("actions"), dict): yield from walk(a["actions"])
        if isinstance(a.get("else"), dict): yield from walk(a["else"].get("actions", {}))

def flow_plan(defn, atts):
    acts = dict(walk(defn["actions"]))
    ctx = {"outputs": {}, "body": {"Att_list": {"value": atts}}, "variables": {}, "actions": {}, "trigger": {}}
    base_from = X.render(acts["Att_base"]["inputs"]["from"], ctx)
    base = [X.render(acts["Att_base"]["inputs"]["select"], dict(ctx, item=i)) for i in base_from]
    plan = [X.render(acts["Att_plan"]["inputs"]["select"], dict(ctx, item=b)) for b in base]
    ctx["body"]["Att_plan"] = plan
    todo = [p for p in plan if X.render(acts["Att_todo"]["inputs"]["where"], dict(ctx, item=p))]
    ctx["body"]["Att_todo"] = todo
    each = X.render(acts["Att_each"]["foreach"], ctx)
    return plan, each, acts, ctx

def row_handling(acts, ctx, entry, parts):
    c = dict(ctx, items={"Att_rows": entry}, variables={"AttParts": parts})
    c["body"] = dict(ctx["body"], Att_row_part=[p for p in parts if X.render(acts["Att_row_part"]["inputs"]["where"], dict(c, item=p))])
    return X.render(acts["Att_row_write"]["inputs"]["parameters"]["item/Handling"], c)

def part_handling(acts, entry, text):
    c = {"outputs": {}, "body": {}, "actions": {}, "trigger": {}, "items": {"Att_each": entry}, "variables": {"AttOne": text}}
    return X.render(acts["Att_part"]["inputs"]["value"]["handling"], c)

KEYS = ("n", "name", "kind", "ext", "size", "handling", "title")
def mismatches(defn):
    bad = []
    for label, atts in CASES.items():
        want_plan, want_read = rules.attachment_plan(atts)
        try:
            plan, each, acts, ctx = flow_plan(defn, atts)
        except X.ExprError as e:
            bad.append(f"{label}: ACTION FAILS {str(e)[:90]}"); continue
        for w, g in zip(want_plan, plan):
            for k in KEYS:
                if w[k] != g.get(k): bad.append(f"{label} #{w['n']} {k}: rules={w[k]!r} flow={g.get(k)!r}")
        if len(want_plan) != len(plan): bad.append(f"{label}: plan length {len(want_plan)} vs {len(plan)}")
        if [p["n"] for p in want_read] != [p["n"] for p in each]: bad.append(f"{label}: read set {[p['n'] for p in want_read]} vs {[p['n'] for p in each]}")
        # every read gives text except the first (a failed read); then the audit row Handling for every attachment
        parts = []
        for k, e in enumerate(each):
            text = "" if k == 0 else "some text"
            ph = part_handling(acts, e, text)
            if ph != rules.attachment_part_handling(e["handling"], text): bad.append(f"{label} part #{e['n']}: {ph!r}")
            parts.append({"n": e["n"], "handling": ph, "chars": len(text)})
        for e in plan:
            part = next((p for p in parts if p["n"] == e["n"]), None)
            got = row_handling(acts, ctx, e, parts)
            if got != rules.attachment_row_handling(e, part): bad.append(f"{label} row #{e['n']}: {got!r} vs {rules.attachment_row_handling(e, part)!r}")
    return bad

fails = []
m = mismatches(DEF)
print("parity on", sum(len(v) for v in CASES.values()), "attachments in", len(CASES), "emails; mismatches:", m[:6])
if m: fails.append("parity")

def mutate(name, fn):
    d = copy.deepcopy(DEF); acts = dict(walk(d["actions"])); fn(acts)
    got = mismatches(d)
    print(f"planted {name}: caught {len(got)}")
    if not got: fails.append(name)

def sub(action, path, old, new):
    def fn(acts):
        node = acts[action]
        for k in path[:-1]: node = node[k]
        before = node[path[-1]]; node[path[-1]] = before.replace(old, new)
        assert node[path[-1]] != before, f"mutation {old!r} did not apply"
    return fn
mutate("inline_not_skipped", sub("Att_plan", ["inputs", "select", "handling"], "or(item()?['inline'],", "or(false,"))
mutate("size_limit_off_by_one", sub("Att_plan", ["inputs", "select", "handling"], f"greater(item()?['size'],{A['max_bytes']})", f"greaterOrEquals(item()?['size'],{A['max_bytes']})"))
mutate("ext_case_sensitive", sub("Att_base", ["inputs", "select", "ext"], "toLower(", "string("))
mutate("item_as_skip", sub("Att_plan", ["inputs", "select", "handling"], "'skip: too large to convert','item'", "'skip: too large to convert','skip: item'"))
mutate("no_read_limit", sub("Att_each", ["foreach"], f",{A['max_per_email']})", ",100)"))
mutate("position_from_zero", sub("Att_base", ["inputs", "select", "n"], "add(item(),1)", "item()"))
mutate("failed_read_hidden", sub("Att_part", ["inputs", "value", "handling"], "concat('failed: ',", "concat('',"))
if fails:
    print("FAILURES:", fails); sys.exit(1)
print("ALL TESTS PASSED")
