"""Class checks for live bugs that had a fix but no offline test (registers/bugs.json points here).
Each check covers the whole class, in every flow, and planted mutations of the built flows must each be caught.
Run: python3 tests/test_bug_classes.py"""
import copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import check_definitions as cd
import expr_eval as X

OUT = os.environ.get("EIT_OUT", "out")
CFG = json.load(open("config.json"))
FLOWS = {f: json.load(open(f"{OUT}/{f}.clientdata.json"))["properties"]["definition"]
         for f in ("process_email", "daily_check", "process_sent", "backfill")}
OPENING_LISTS = {CFG["issue_list_id"]: "Issue Tracker", CFG["tasks_list_id"]: "Tasks", CFG["task_events_list_id"]: "Task Events"}


def creates(defn, table):
    """(name, action, ancestors) of every PostItem to the given SharePoint list."""
    for n, a, anc in cd._tree(defn["actions"]):
        i = a.get("inputs") if isinstance(a.get("inputs"), dict) else {}
        if (i.get("host") or {}).get("operationId") == "PostItem" and (i.get("parameters") or {}).get("table") == table:
            yield n, a, anc


def bug_backfill_owns_live_conversations(flows):
    """BUG-BF-DUP (live 2026-12-09, LIVE_TEST_LOG row 24): Outlook gave replies a new conversation id, the live flows had
    already logged them, and the backfill opened duplicate issues. Rule: in the backfill, every write that opens an
    issue, task or task event sits inside BF_new_conv's true branch; BF_new_conv requires both 'no issue for this
    conversation' and 'no row logged by a live flow'; a live row is any log row whose MessageId is not 'backfill:...'."""
    d, probs = flows["backfill"], []
    tree = {n: (a, anc) for n, a, anc in cd._tree(d["actions"])}
    for table, label in OPENING_LISTS.items():
        for n, a, anc in creates(d, table):
            if "BF_new_conv" not in [x for x, _ in anc]:
                probs.append(f"backfill writes to {label} in '{n}' outside BF_new_conv")
    cond = json.dumps(tree.get("BF_new_conv", ({}, ()))[0].get("expression"))
    for need in ("empty(body('BF_live_rows'))", "empty(body('BF_known')?['value'])"):
        if need not in cond:
            probs.append(f"BF_new_conv does not require {need}")
    where = ((tree.get("BF_live_rows", ({}, ()))[0].get("inputs") or {}).get("where")) or "@false"
    for mid, live in (("backfill:AAMk1", False), ("AAMkADlive=", True), (None, True), ("", True)):  # startsWith ignores case (register S1)
        try:
            got = X.evaluate(where[1:], {"item": {"MessageId": mid}})
        except X.ExprError as e:
            got = f"error {e}"
        if got is not live:
            probs.append(f"BF_live_rows on MessageId {mid!r}: got {got}, want {live}")
    return probs


def bug_log_rows_have_received_at(flows):
    """BUG-DIGEST-RECEIVEDAT (live 2026-12-09, LIVE_TEST_LOG row 30): backfill log rows had no ReceivedAt, so the daily
    check's recent-window read missed them and flagged their events as citing an unknown email. Rule: every Email Log
    row any flow creates sets ReceivedAt to a non-empty value."""
    probs = []
    for f, d in flows.items():
        for n, a, _ in creates(d, CFG["email_log_list_id"]):
            v = a["inputs"]["parameters"].get("item/ReceivedAt")
            if not (isinstance(v, str) and v.strip()):
                probs.append(f"{f}.{n} creates an Email Log row without ReceivedAt")
    return probs


CHECKS = [bug_backfill_owns_live_conversations, bug_log_rows_have_received_at]


def find(d, name):
    return next(a for n, a, _ in cd._tree(d["actions"]) if n == name)


def m_drop_live_term(f):
    c = find(f["backfill"], "BF_new_conv"); c["expression"]["and"] = [t for t in c["expression"]["and"] if "BF_live_rows" not in json.dumps(t)]
def m_live_rows_wrong(f):
    find(f["backfill"], "BF_live_rows")["inputs"]["where"] = "@startsWith(coalesce(item()?['MessageId'],''),'backfill:')"
def m_wrong_field(f):
    find(f["backfill"], "BF_live_rows")["inputs"]["where"] = "@not(startsWith(coalesce(item()?['Title'],''),'backfill:'))"
def m_issue_outside(f):
    d = f["backfill"]; parent = next(a for n, a, _ in cd._tree(d["actions"]) if isinstance(a.get("actions"), dict) and "BF_new_conv" in a["actions"])
    inner = next(a for n, a, _ in cd._tree(d["actions"]) if isinstance(a.get("actions"), dict) and "BF_issue" in a["actions"])
    parent["actions"]["BF_issue"] = inner["actions"].pop("BF_issue")
def m_no_received_backfill(f):
    del find(f["backfill"], "BF_claim")["inputs"]["parameters"]["item/ReceivedAt"]
def m_no_received_flow1(f):
    n, a, _ = next(creates(f["process_email"], CFG["email_log_list_id"])); a["inputs"]["parameters"]["item/ReceivedAt"] = ""

MUTANTS = [(m_drop_live_term, 0), (m_live_rows_wrong, 0), (m_wrong_field, 0), (m_issue_outside, 0),
           (m_no_received_backfill, 1), (m_no_received_flow1, 1)]

bad = 0
for chk in CHECKS:
    p = chk(FLOWS)
    print(("PASS " if not p else "FAIL ") + chk.__name__ + ("" if not p else ": " + "; ".join(p)))
    bad += bool(p)
for m, which in MUTANTS:
    f = copy.deepcopy(FLOWS)
    try:
        m(f); caught = bool(CHECKS[which](f))
    except Exception as e:  # a mutant that breaks the check's own reading counts as caught only if it is a check error
        caught = False; print(f"  mutant {m.__name__} raised {e!r}")
    print(("PASS" if caught else "FAIL") + f" mutant caught by {CHECKS[which].__name__}: {m.__name__}")
    bad += not caught
print("FAIL" if bad else f"PASS all ({len(CHECKS)} checks, {len(MUTANTS)}/{len(MUTANTS)} mutants caught)")
sys.exit(1 if bad else 0)
