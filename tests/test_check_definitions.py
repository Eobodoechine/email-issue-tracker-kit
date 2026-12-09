import copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import check_definitions as cd

L = lambda f: json.load(open(os.path.join(ROOT, "out", f)))
N1, N2 = L("process_email.clientdata.json"), L("daily_check.clientdata.json")
O1, O2 = L("process_email.v1.clientdata.json"), L("daily_check.v1.clientdata.json")
fails = []
def expect(c, msg):
    if not c:
        fails.append(msg); print("FAIL:", msg)

def failed(r): return {g.split()[0] for g, ok, _ in r if not ok}

# new build: everything passes
r = cd.check(N1, N2)
expect(len(r) == 13, "expected 13 gates (9 + expression length + nesting + references + empty createArray)")
expect(not failed(r), f"new build failing gates: {failed(r)} {[x for x in r if not x[1]]}")

# old v1 build
ro = cd.check(O1, O2)
print("v1 failing gates:", sorted(failed(ro)))
expect({"1", "2", "4", "9"} <= failed(ro), "v1 must fail gates 1,2,4,9")

def acts(d): return d["properties"]["definition"]["actions"]
def find(a, name):
    for n, x, _, _ in cd.walk(a):
        if n == name: return x
    raise KeyError(name)

def plant_1(a, t): del t["properties"]["definition"]["triggers"]["When_a_new_email_arrives"]["runtimeConfiguration"]
def plant_2(a, t):
    find(a, "Find_task_cmd")["inputs"]["parameters"]["$filter"] = "TaskKey eq '@{outputs('Msg')?['id']}'"
def plant_3a(a, t): del find(a, "Open_tasks")["inputs"]["parameters"]["$top"]
def plant_3b(a, t): find(a, "Find_dupe")["inputs"]["parameters"]["$filter"] = "ID gt 0"
def plant_4a(a, t): a["Catch"]["runAfter"] = {"Try": ["Failed"]}
def plant_4b(a, t):
    a["Stray"] = copy.deepcopy(find(a, "Finalize_processed")); a["Stray"]["runAfter"] = {}
def plant_5(a, t):
    a["Try"]["actions"]["Mail"] = {"type": "OpenApiConnection", "runAfter": {},
        "inputs": {"host": {"operationId": "SendEmailV2"}, "parameters": {}}}
def plant_6a(a, t):
    c = copy.deepcopy(find(a, "Run_triage_prompt")); c["runAfter"] = {}
    a["Try"]["actions"]["Run_triage_2"] = c
def plant_6b(a, t):
    find(a, "Decide")["inputs"] = "@outputs('AI')?['x']"
def plant_7(a, t): find(a, "Decide")["runAfter"] = {"Nope": ["Succeeded"]}
def plant_8(a, t): del find(a, "Event_done")["inputs"]["parameters"]["item/Title"]
def plant_9(a, t):  # the pre-fix Msg body cut
    find(a, "Msg")["inputs"]["body"] = "@{substring(coalesce(triggerOutputs()?['body/body'],''),0,min(length(coalesce(triggerOutputs()?['body/body'],'')),15000))}"

for gate, fn in [("1", plant_1), ("2", plant_2), ("3", plant_3a), ("3", plant_3b),
                 ("4", plant_4a), ("4", plant_4b), ("5", plant_5), ("6", plant_6a),
                 ("6", plant_6b), ("7", plant_7), ("8", plant_8), ("9", plant_9)]:
    t = copy.deepcopy(N1); fn(acts(t), t)
    got = failed(cd.check(t, N2))
    expect(got == {gate}, f"plant {fn.__name__}: expected only gate {gate}, got {got}")
    print(f"planted {fn.__name__}: failed {sorted(got)}")

# flow 2 plants (daily check)
def plant_f2_page(a, t):
    find(a, "Log_all")["runtimeConfiguration"] = {"paginationPolicy": {"minimumItemCount": 100000}}
def plant_f2_scan(a, t): find(a, "Tasks_all")["inputs"]["parameters"]["$filter"] = "ID gt 0"
def plant_f2_top(a, t): find(a, "Events_all")["inputs"]["parameters"]["$top"] = 10000
def plant_f2_inject(a, t):
    find(a, "Log_all")["inputs"]["parameters"]["$filter"] = "Title eq '@{outputs('Control_row')?['Title']}'"
for gate, fn in [("3", plant_f2_page), ("3", plant_f2_scan), ("3", plant_f2_top), ("2", plant_f2_inject)]:
    t = copy.deepcopy(N2); fn(acts(t), t)
    got = failed(cd.check(N1, t))
    expect(got == {gate}, f"plant {fn.__name__}: expected only gate {gate}, got {got}")
    print(f"planted {fn.__name__}: failed {sorted(got)}")

# flow 4 (sent email): clean build passes gate 10; each plant fails only gate 10
N4 = L("process_sent.clientdata.json")
r4 = cd.check(N1, N2, N4)
expect(len(r4) == 14 and not failed(r4), f"sent flow gates: {[x for x in r4 if not x[1]]}")
def plant_s_conc(a, t): t["properties"]["definition"]["triggers"]["When_I_send_an_email"]["runtimeConfiguration"] = {}
def plant_s_write(a, t): a["Loose_write"] = copy.deepcopy(find(a, "Finalize_s"))
def plant_s_inject(a, t): find(a, "Find_issue")["inputs"]["parameters"]["$filter"] = "ConversationId eq '@{outputs('Msg')?['conversationId']}'"
def plant_s_cut(a, t): find(a, "Notes_s")["inputs"]["value"] = "@{substring(variables('Notes'),0,min(length(variables('Notes')),100))}"
for fn in (plant_s_conc, plant_s_write, plant_s_inject, plant_s_cut):
    t = copy.deepcopy(N4); fn(acts(t), t)
    got = failed(cd.check(N1, N2, t))
    expect(got == {"10"}, f"plant {fn.__name__}: expected only gate 10, got {got}")
    print(f"planted {fn.__name__}: failed {sorted(got)}")

# flow 5 (backfill) gates 11 and 12
N5 = L("backfill.clientdata.json")
r5 = cd.check(N1, N2, N4, N5)
expect(len(r5) == 15 and not failed(r5), f"backfill gates: {[x for x in r5 if not x[1]]}")
def plant_b_conc(a, t): t["properties"]["definition"]["triggers"]["Every_few_hours"]["runtimeConfiguration"] = {}
def plant_b_write(a, t): a["Loose_state"] = copy.deepcopy(find(a, "BF_save"))
def plant_b_long(a, t): find(a, "BF_sides")["inputs"] = "@concat('" + "x" * 9000 + "')"
def plant_b_deep(a, t):  # the shape that was refused live: wrap the task creation in two more conditions
    node = find(a, "BF_open_if")["actions"]
    inner = {k: node.pop(k) for k in list(node) if k.startswith("BF_task") or k == "BF_count_open"}
    node["Deep1"] = {"type": "If", "expression": {"equals": [1, 1]}, "runAfter": {"BF_set_key": ["Succeeded"]},
                     "actions": {"Deep2": {"type": "If", "expression": {"equals": [1, 1]}, "runAfter": {}, "actions": {
                         "Deep3": {"type": "If", "expression": {"equals": [1, 1]}, "runAfter": {}, "actions": dict(inner, BF_task=dict(inner["BF_task"], runAfter={})), "else": {"actions": {}}}}, "else": {"actions": {}}}},
                     "else": {"actions": {}}}
for fn, gate in ((plant_b_conc, {"11"}), (plant_b_write, {"11"}), (plant_b_long, {"12"}), (plant_b_deep, {"13"})):
    t = copy.deepcopy(N5); fn(acts(t), t)
    got = failed(cd.check(N1, N2, N4, t))
    expect(got == gate, f"plant {fn.__name__}: expected {gate}, got {got}")
    print(f"planted {fn.__name__}: failed {sorted(got)}")

# gate 14: references resolve and names are unique, in any flow. Each plant must fail only gate 14.
def _swap(t, old, new):  # change one reference inside one action of t
    for n, x, _ in cd._tree(acts(t)):
        own = cd._own_json(x)
        if old in own:
            for k in [k for k in x if k not in ("actions", "else")]:
                x[k] = json.loads(json.dumps(x[k]).replace(old, new))
            return n
    raise AssertionError("reference not found: " + old)
def plant_14_output(t): _swap(t, "outputs('Msg')", "outputs('Msg_old')")      # a rename that missed one use
def plant_14_items(t): _swap(t, "items('Att_each')", "items('Att_rows_each')")  # loop variable of a loop that is not around it
def plant_14_var(t): _swap(t, "variables('IssueKey')", "variables('Issue_Key')")
def plant_14_dupe(t):  # the same name twice: a copy of a top-level action inside a nested scope
    a = acts(t); nested = next(x for n, x, anc in cd._tree(a) if x.get("type") == "Scope" and x.get("actions"))
    nested["actions"]["Msg"] = dict(copy.deepcopy(a["Msg"]), runAfter={})
for fn, flow in ((plant_14_output, 1), (plant_14_items, 1), (plant_14_var, 1), (plant_14_dupe, 1)):
    t = copy.deepcopy(N1); fn(t)
    got = failed(cd.check(t, N2, N4, N5))
    expect(got == {"14"}, f"plant {fn.__name__}: expected only gate 14, got {got} {[d for g, ok, d in cd.check(t, N2, N4, N5) if not ok]}")
    print(f"planted {fn.__name__}: failed {sorted(got)}")
def plant_15(t): _swap(t, "json('[]')", "createArray()")  # the pattern the cloud probe caught
for flow, base in ((1, N1), (5, N5)):
    t = copy.deepcopy(base); plant_15(t)
    got = failed(cd.check(*(t if i == flow else x for i, x in ((1, N1), (2, N2), (4, N4), (5, N5)))))
    expect(got == {"15"}, f"plant empty createArray in flow {flow}: expected only gate 15, got {got}")
    print(f"planted empty createArray in flow {flow}: failed {sorted(got)}")
t = copy.deepcopy(N5); _swap(t, "variables('", "variables('zz_")
got = failed(cd.check(N1, N2, N4, t)); expect(got == {"14"}, f"plant backfill variable: expected only gate 14, got {got}")
print(f"planted backfill variable: failed {sorted(got)}")

if fails:
    print(len(fails), "FAILURES"); sys.exit(1)
print("ALL TESTS PASSED")
