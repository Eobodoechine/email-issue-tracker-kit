"""Cloud-behaviour register gate (registers/cloud_behaviors.json).

Why: expr_eval.py is our stand-in for the Power Automate expression engine. Every parity test trusts it, and it was
wrong once (substring on empty text failed live but passed offline). This gate keeps the stand-in honest:
  1. every function the four generated flows use has at least one case in the register (context functions such as
     outputs() or items() are listed by name; they are exercised by the live flows themselves);
  2. every case the cloud has answered is re-run in expr_eval.py and must give the same value, or fail in both;
  3. cases the cloud has not answered yet are listed. --strict (used by release.py --package) fails on them.

Usage:
  python3 cloud_behaviors.py                 gate (exit 1 on a missing function or a disagreement)
  python3 cloud_behaviors.py --strict        also fail while any case is unanswered
  python3 cloud_behaviors.py --probe         write out/probe_cloud.js: paste it on the Dataverse org page; it creates
                                             and turns on flow 'zz probe cloud behaviors' (no AI, no mail), which saves
                                             its answers to Shared Documents/zz_probe_cloud_<run>.json, then
                                             out/probe_cloud_read.js reads that file back
  python3 cloud_behaviors.py --record results.json --evidence "trial probe 2026-12-09"
                                             write the cloud's answers into the register
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REG = os.path.join(HERE, "registers", "cloud_behaviors.json")
FLOWS = ["process_email", "daily_check", "process_sent", "backfill"]
NOW = "2026-12-09T12:00:00.0000000Z"  # fixed clock for utcNow() cases offline

sys.path.insert(0, HERE)
import check_definitions as cd  # noqa: E402
import expr_eval  # noqa: E402

_LIT = re.compile(r"'(?:[^']|'')*'")
_FN = re.compile(r"(?<![A-Za-z0-9_.?\]])([A-Za-z][A-Za-z0-9]*)\s*\(")


def used_functions(defs):
    """Lower-case names of every function called in expressions (string literals removed first) and every
    operator of a condition object, across the given definitions."""
    used = set()

    def exprs(s):
        if s.startswith("@") and not s.startswith("@@") and not s.startswith("@{"):
            yield s[1:]
        yield from cd.interpolations(s)

    def ops(o):
        if isinstance(o, dict):
            for k, v in o.items():
                used.add(k.lower()); ops(v)
        elif isinstance(o, list):
            for v in o:
                ops(v)
        elif isinstance(o, str):
            scan(o)

    def scan(x):
        if isinstance(x, str):
            for e in exprs(x):
                used.update(f.lower() for f in _FN.findall(_LIT.sub("''", e)))
        elif isinstance(x, dict):
            for k, v in x.items():
                (ops if k == "expression" and isinstance(v, dict) else scan)(v)
        elif isinstance(x, list):
            for v in x:
                scan(v)
    for d in defs:
        scan(d)
    return used


def same(a, b):
    """Cloud value vs evaluator value: numbers by value, booleans never equal numbers, containers deeply."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


def offline(expr):
    try:
        return {"ok": expr_eval.evaluate(expr, {"now": NOW})}
    except expr_eval.ExprError as e:
        return {"error": str(e)[:160]}


def gate(reg, defs):
    """Returns (problems, unanswered, report lines)."""
    probs, unanswered, lines = [], [], []
    covered = {c["fn"] for c in reg["cases"]} | set(reg["context_functions"])
    used = used_functions(defs)
    missing = sorted(used - covered)
    if missing:
        probs.append("functions used by the flows with no case in the register: " + ", ".join(missing))
    ids = [c["id"] for c in reg["cases"]]
    if len(set(ids)) != len(ids):
        probs.append("duplicate case ids: " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
    agree = 0
    for c in reg["cases"]:
        if "cloud" not in c:
            unanswered.append(c["id"]); continue
        if c.get("offline") is False:
            continue
        got, want = offline(c["expr"]), c["cloud"]
        if ("error" in want) != ("error" in got) or ("ok" in want and not same(want["ok"], got.get("ok"))):
            probs.append(f"{c['id']} {c['expr']}: cloud gave {json.dumps(want)[:120]}, expr_eval gives {json.dumps(got)[:120]}")
        else:
            agree += 1
    lines.append(f"{len(used)} functions used, all {'covered' if not missing else 'NOT covered'}; {len(reg['cases'])} cases, "
                 f"{agree} agree with the cloud, {len(unanswered)} not yet answered by the cloud")
    return probs, unanswered, lines


def load_defs():
    return [cd._defn(json.load(open(os.path.join(HERE, "out", f + ".clientdata.json")))) for f in FLOWS]


PROBE_JS = r"""(async () => {
// Creates and turns on 'zz probe cloud behaviors' (Recurrence: turning it on runs it once). Each case is one Compose,
// chained so that a failure does not stop the next one. The flow saves every action's status and output to
// Shared Documents/zz_probe_cloud_<run>.json. A case the designer refuses at save time is removed and reported.
const CASES = __CASES__, CONN = __CONN__, SITE = __SITE__, NAME = 'zz probe cloud behaviors';
const ANY = ['Succeeded', 'Failed', 'Skipped', 'TimedOut'];
const H = {'Accept': 'application/json', 'Content-Type': 'application/json; charset=utf-8', 'Prefer': 'return=representation'};
const rejected = {};
const build = cases => {
  const acts = {}; let prev = null; const shape = {};
  for (const c of cases) {
    const n = 'P_' + c.id;
    acts[n] = {type: 'Compose', runAfter: prev ? {[prev]: ANY} : {}, inputs: '@' + c.expr}; prev = n;
    shape[c.id] = {s: `@{actions('${n}')?['status']}`, o: `@outputs('${n}')`, e: `@{coalesce(actions('${n}')?['error']?['message'],'')}`};
  }
  acts.Shape = {type: 'Compose', runAfter: {[prev]: ANY}, inputs: shape};
  acts.Save = {type: 'OpenApiConnection', runAfter: {Shape: ANY}, inputs: {host: {connectionName: 'shared_sharepointonline', operationId: 'CreateFile',
    apiId: '/providers/Microsoft.PowerApps/apis/shared_sharepointonline'}, parameters: {dataset: SITE, folderPath: '/Shared Documents',
    name: "zz_probe_cloud_@{workflow()?['run']?['name']}.json", body: "@{string(outputs('Shape'))}"}, authentication: "@parameters('$authentication')"}};
  return {properties: {connectionReferences: {shared_sharepointonline: {runtimeSource: 'embedded', connection: {connectionReferenceLogicalName: CONN},
    api: {name: 'shared_sharepointonline'}}}, definition: {$schema: 'https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#',
    contentVersion: '1.0.0.0', parameters: {$connections: {defaultValue: {}, type: 'Object'}, $authentication: {defaultValue: {}, type: 'SecureObject'}},
    triggers: {Once: {type: 'Recurrence', recurrence: {frequency: 'Day', interval: 1}}}, actions: acts}}, schemaVersion: '1.0.0.0'};
};
let cases = CASES.slice(), last = '';
const cr = await fetch('/api/data/v9.2/workflows', {method: 'POST', headers: H, body: JSON.stringify({category: 5, type: 1, primaryentity: 'none', name: NAME, clientdata: JSON.stringify(build(cases))})});
const ct = await cr.text();
if (!cr.ok) { window.__probe = 'create failed: ' + ct.slice(0, 300); return; }
const id = JSON.parse(ct).workflowid; window.__probeId = id;
// The platform validates expressions when the flow is turned on: drop a refused case and try again.
let on = null;
for (let attempt = 0; attempt < 40; attempt++) {
  on = await fetch(`/api/data/v9.2/workflows(${id})`, {method: 'PATCH', headers: H, body: JSON.stringify({statecode: 1, statuscode: 2})});
  if (on.ok) break;
  last = (await on.text()).slice(0, 800); const m = last.match(/P_([A-Za-z0-9]+)/);
  if (!m || !cases.some(c => c.id === m[1])) break;
  rejected[m[1]] = {s: 'Rejected', e: last.replace(/\s+/g, ' ').slice(0, 300)}; cases = cases.filter(c => c.id !== m[1]);
  await fetch(`/api/data/v9.2/workflows(${id})`, {method: 'PATCH', headers: H, body: JSON.stringify({clientdata: JSON.stringify(build(cases))})});
}
window.__probeRejected = rejected;
window.__probe = `on ${on && on.ok}; ${cases.length} cases in the flow; refused when turned on: ${Object.keys(rejected).join(',') || 'none'}` + (on && on.ok ? '' : '; last error: ' + last.replace(/[^A-Za-z0-9 .,:_'()-]/g, ' ').slice(0, 300));
})(); 'started: read window.__probe in a few seconds'"""

OFF_JS = r"""(async () => {
// Run on the Dataverse org page after the probe has saved its file: turns the probe flow off (it is a daily Recurrence).
const H = {'Accept': 'application/json', 'Content-Type': 'application/json; charset=utf-8'};
const r = await (await fetch("/api/data/v9.2/workflows?$select=workflowid,statecode&$filter=name eq 'zz probe cloud behaviors'", {headers: H})).json();
for (const w of r.value) await fetch(`/api/data/v9.2/workflows(${w.workflowid})`, {method: 'PATCH', headers: H, body: JSON.stringify({statecode: 0, statuscode: 1})});
return 'turned off ' + r.value.length;
})()"""

READ_JS = r"""(async () => {
// Run on the SharePoint site: returns the newest probe result file's text.
const H = {Accept: 'application/json;odata=nometadata'};
const r = await fetch("/_api/web/GetFolderByServerRelativeUrl('Shared Documents')/Files?$select=Name,ServerRelativeUrl,TimeCreated&$filter=startswith(Name,'zz_probe_cloud_')&$orderby=TimeCreated desc&$top=1", {headers: H});
const f = (await r.json()).value[0]; if (!f) return 'no probe file yet';
return await (await fetch(`/_api/web/GetFileByServerRelativeUrl('${f.ServerRelativeUrl}')/$value`)).text();
})()"""


def write_probe(reg):
    cfg = json.load(open(os.path.join(HERE, "config.json")))
    todo = [{"id": c["id"], "expr": c["expr"]} for c in reg["cases"] if "cloud" not in c]
    js = (PROBE_JS.replace("__CASES__", json.dumps(todo)).replace("__CONN__", json.dumps(cfg["connection_references"]["sp"]))
          .replace("__SITE__", json.dumps(cfg["sharepoint_site"])))
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    open(os.path.join(HERE, "out", "probe_cloud.js"), "w").write(js)
    open(os.path.join(HERE, "out", "probe_cloud_read.js"), "w").write(READ_JS)
    open(os.path.join(HERE, "out", "probe_cloud_off.js"), "w").write(OFF_JS)
    print(f"ok: out/probe_cloud.js ({len(todo)} unanswered cases) and out/probe_cloud_read.js")


def record(reg, results, evidence):
    """results: {id: {s: status, o: output, e: error}} from the probe file, plus save-time rejections."""
    n = 0
    for c in reg["cases"]:
        r = results.get(c["id"])
        if not r:
            continue
        if r.get("s") == "Succeeded":
            c["cloud"] = {"ok": r.get("o")}
        elif r.get("s") in ("Failed", "Rejected"):
            c["cloud"] = {"error": (r.get("e") or r["s"])[:200]}
        else:
            continue
        c["evidence"] = evidence + (" (refused when the flow was saved)" if r.get("s") == "Rejected" else ""); n += 1
    json.dump(reg, open(REG, "w"), indent=1, ensure_ascii=False)
    print(f"recorded {n} cloud answers")


def main(argv):
    reg = json.load(open(REG))
    if "--probe" in argv:
        write_probe(reg); return 0
    if "--record" in argv:
        res = json.load(open(argv[argv.index("--record") + 1]))
        ev = argv[argv.index("--evidence") + 1] if "--evidence" in argv else "probe"
        record(reg, res, ev); return 0
    probs, unanswered, lines = gate(reg, load_defs())
    for line in lines:
        print(line)
    for p in probs:
        print("FAIL " + p)
    if unanswered:
        print(("FAIL" if "--strict" in argv else "note") + f": not yet answered by the cloud: {', '.join(unanswered[:30])}"
              + (f" (+{len(unanswered) - 30} more)" if len(unanswered) > 30 else "") + "  -> python3 cloud_behaviors.py --probe")
    bad = probs or ("--strict" in argv and unanswered)
    print("FAIL cloud-behaviour register" if bad else "PASS cloud-behaviour register")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
