"""Golden check: runs the REAL generated flow expressions (out/process_email.clientdata.json) on every golden
fixture with expr_eval, then compares each stage two ways:
  parity      flow result == rules.py reference result        (the flow implements the written rules)
  correctness flow result == fixture 'expected' labels        (the rules give the right business answer)
Known-failure fixtures must fail correctness (they document WP2 work) but must still pass parity.
Exit code 0 only if there are no unexpected results. Pure code; no AI, no network."""
import copy, glob, json, sys
import expr_eval as X
import rules

import os
FLOW = json.load(open(os.environ.get("GOLDEN_FLOW", "out/process_email.clientdata.json")))["properties"]["definition"]
LIMITS = json.load(open("vocab.json"))["limits"]


def find(defn, name):
    """Find an action by name anywhere in a definition (scopes, ifs, loops)."""
    def walk(actions):
        for n, a in actions.items():
            if n == name:
                return a
            for key in ("actions",):
                if key in a:
                    r = walk(a[key])
                    if r:
                        return r
            if "else" in a and a["else"].get("actions"):
                r = walk(a["else"]["actions"])
                if r:
                    return r
        return None
    a = walk(defn["actions"])
    if a is None:
        raise KeyError(name)
    return a


def cond(c, ctx):
    """Evaluate an If action's condition object."""
    (op, args), = c.items()
    if op == "and":
        return all(cond(x, ctx) for x in args)
    if op == "or":
        return any(cond(x, ctx) for x in args)
    if op == "not":
        return not cond(args[0], ctx)
    a, b = (X.render(v, ctx) for v in args)
    return {"equals": lambda: X.wdl_equals(a, b), "greater": lambda: a > b, "greaterOrEquals": lambda: a >= b,
            "less": lambda: a < b, "lessOrEquals": lambda: a <= b}[op]()


def compose(name, ctx):
    ctx["outputs"][name] = X.render(find(FLOW, name)["inputs"], ctx)
    return ctx["outputs"][name]


def query(name, ctx):
    a = find(FLOW, name)["inputs"]
    src = X.render(a["from"], ctx) or []
    out = []
    for it in src:
        c2 = dict(ctx, item=it)
        if X.render(a["where"], c2):
            out.append(it)
    ctx["body"][name] = out
    return out


def run_flow(fx):
    e = fx["email"]
    trig = {"body/subject": e.get("subject"), "body/from": e.get("from"), "body/id": e.get("id"),
            "body/conversationId": e.get("conversationId"), "body/receivedDateTime": e.get("received"),
            "body/body": e.get("body")}
    ctx = {"outputs": {}, "body": {}, "variables": {}, "actions": {}, "trigger": trig, "now": e.get("received")}
    # trigger condition (tracker-check skip)
    tcond = list(FLOW["triggers"].values())[0]["conditions"][0]["expression"]
    if not X.render(tcond, ctx):
        return {"route": "tracker_skip"}
    for n in ("Msg", "Tag_tail", "Tag_raw", "Tag"):
        compose(n, ctx)
    # claim decision table
    cr = fx.get("claim_row")
    attempts = 1
    if cr is not None:
        ctx["outputs"]["Claim_row"] = {"ID": 1, "Title": "t", "Outcome": {"Value": cr.get("Outcome")}, "Attempts": cr.get("Attempts")}
        if cond(find(FLOW, "Claim_is_final")["expression"], ctx):
            return {"route": "duplicate"}
        if cond(find(FLOW, "Claim_cap_check")["expression"], ctx):
            return {"route": "failed_attempt_cap"}
        attempts = (cr.get("Attempts") or 0) + 1
    ex = fx.get("existing_issue")
    ctx["variables"].update({"Attempts": attempts, "IssueKey": ex["IssueKey"] if ex else rules.NEW_ISSUE_KEY})
    cmd = compose("Cmd", ctx)
    for n in ("Ignore_sender_hits", "Ignore_subject_hits", "High_hits"):
        query(n, ctx)
    for n in [k for k in find(FLOW, "Try")["actions"] if k.startswith("Cat_")]:
        query(n, ctx)
    out = {"tag": ctx["outputs"]["Tag"], "command": {"kind": cmd["kind"] or "none", "num": cmd["num"], "allowed": cmd["allowed"]}}
    if cond(find(FLOW, "If_command")["expression"], ctx):
        return dict(out, route="command")
    def mkrow(x):
        return {"ID": 7, "IssueKey": x.get("IssueKey"), "Title": x.get("Title", "Existing"), "Category": x.get("Category"),
                "Priority": {"Value": x.get("Priority")} if x.get("Priority") else None,
                "Status": {"Value": x.get("Status")} if x.get("Status") else None,
                "LastMessageId": x.get("LastMessageId"), "EmailCount": x.get("EmailCount"), "Summary": "",
                "ThreadKey": x.get("ThreadKey")}
    ctx["body"]["Find_issue"] = {"value": [mkrow(ex)] if ex else []}
    # thread fallback: run the real key composes, the real guard, then the real row choice
    for n in [k for k in find(FLOW, "Try")["actions"] if k.startswith(("Subj_", "Tag_at", "Tag_end"))] + ["Thread_key"]:
        compose(n, ctx)
    ti = fx.get("thread_issue")
    ctx["variables"]["ThreadRows"] = []
    if cond(find(FLOW, "Find_thread_if")["expression"], ctx):
        ctx["variables"]["ThreadRows"] = [mkrow(ti)] if ti else []
    rows = compose("Issue_rows", ctx)
    matched_by = compose("Matched_by", ctx)
    ex = ex if ex else (ti if matched_by == "thread" else None)
    ctx["variables"]["IssueKey"] = ex["IssueKey"] if ex else rules.NEW_ISSUE_KEY
    out["thread_key"], out["matched_by"] = ctx["outputs"]["Thread_key"], matched_by
    if cond(find(FLOW, "If_ignored")["expression"], ctx):
        return dict(out, route="ignored")
    # AI: a fresh call (no stored proposal in these fixtures)
    ai = fx.get("ai")
    ctx["outputs"]["Need_ai"] = True
    if ai is None:
        ctx["actions"]["Run_triage_prompt"] = {"status": "Skipped"}
        ctx["body"]["Run_triage_prompt"] = None
    else:
        ctx["actions"]["Run_triage_prompt"] = {"status": ai.get("status")}
        ctx["body"]["Run_triage_prompt"] = ({"responsev2": {"predictionOutput": {"structuredOutput": ai.get("structuredOutput")}}}
                                            if ai.get("status") == "Succeeded" else {"error": {"message": "failed"}})
    ctx["body"]["Get_proposal"] = {"value": []}
    for n in ("AI_status", "AI", "AI_guarded"):
        compose(n, ctx)
    query("AI_done_keys", ctx)
    # client list: the flow's own query over the fixture's Clients rows (none = no client)
    ctx["body"]["Client_rows"] = {"value": fx.get("clients") or []}
    query("Client_match", ctx)
    compose("Client", ctx)
    dec = compose("Decide", ctx)
    notes = X.render(find(FLOW, "Set_notes")["inputs"]["value"], ctx)
    g = ctx["outputs"]["AI_guarded"]
    keys, dues = [], []
    for it in g["items"]:
        c2 = dict(ctx, item=it)
        for n in ("Task_text_raw", "Task_text", "Norm", "Text_key", "Due_raw", "Due_shape", "Due_safe", "Due_valid", "Due"):
            compose(n, c2)
        if len(c2["outputs"]["Task_text"]) > 0:
            keys.append(c2["outputs"]["Text_key"])
            dues.append(c2["outputs"]["Due"])
    return dict(out, route="updated" if ex else "created", category=dec["category"], priority=dec["priority"],
                status=dec["status"], title=dec["title"], count_increment=dec["count_increment"],
                ai_status=ctx["outputs"]["AI_status"], kept_action_items=len(g["items"]), task_keys=keys, due_dates=dues,
                notes=notes, summary=g["summary"], latest_update=g["latest_update"], requester_name=g["requester_name"],
                draft_reply=g["draft_reply"])


COMPARE = ["route", "tag", "thread_key", "matched_by", "command", "category", "priority", "status", "title", "count_increment", "ai_status",
           "kept_action_items", "task_keys", "due_dates"]


def diff(a, b, keys):
    return [k for k in keys if k in a and k in b and a[k] != b[k]]


def main():
    fixtures = [json.load(open(f)) for f in sorted(glob.glob("golden/*.json"))]
    bad, kf_ok, kf_unexpected, by_slice = [], 0, [], {}
    for fx in fixtures:
        try:
            flow = run_flow(copy.deepcopy(fx))
        except X.ExprError as err:
            bad.append((fx["id"], "flow expression error", str(err)[:200]))
            continue
        ref = rules.process(copy.deepcopy(fx))
        exp = fx["expected"]
        parity = diff(flow, ref, COMPARE)
        # Notes: every reference note line must appear in the flow's notes; every expected marker too
        for line in [l for l in (ref.get("notes") or "").split("\n") if l]:
            if line not in (flow.get("notes") or ""):
                parity.append("notes")
                break
        correct = diff(flow, exp, [k for k in COMPARE if k in exp])
        for m in exp.get("notes_contains", []):
            if m not in (flow.get("notes") or ""):
                correct.append("notes_contains")
        for s in fx["slices"]:
            by_slice.setdefault(s, [0, 0])[0] += 1
        if parity:
            bad.append((fx["id"], "PARITY flow!=rules on " + ",".join(sorted(set(parity))),
                        {k: (flow.get(k), ref.get(k)) for k in set(parity) if k != "notes"}))
        if fx.get("known_failure"):
            if correct:
                kf_ok += 1
            else:
                kf_unexpected.append(fx["id"])
        elif correct:
            bad.append((fx["id"], "WRONG vs expected on " + ",".join(sorted(set(correct))),
                        {k: (flow.get(k), exp.get(k)) for k in set(correct) if k != "notes_contains"}))
        else:
            for s in fx["slices"]:
                by_slice[s][1] += 1
    print("slice           fixtures  pass")
    for s in sorted(by_slice):
        print(f"{s:15s} {by_slice[s][0]:8d}  {by_slice[s][1]:4d}")
    for b in bad:
        print("FAIL", *b)
    for k in kf_unexpected:
        print("FAIL known failure unexpectedly passes:", k)
    ok = not bad and not kf_unexpected
    print(f"{'PASS' if ok else 'FAIL'}: {len(fixtures)} fixtures | parity+correct failures {len(bad)} | "
          f"known failures still failing {kf_ok} | unexpectedly passing {len(kf_unexpected)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
