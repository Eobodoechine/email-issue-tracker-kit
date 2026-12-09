"""Static gate over generated flow definitions.

Usage: python3 check_definitions.py [process_email.json daily_check.json]
Defaults to the NEW build in out/. Exit 1 on any failing gate.
check(defn1, defn2) -> list of (gate, ok, details); defn1 = flow 1 (process_email),
defn2 = flow 2 (daily_check). Either the full clientdata JSON or the bare definition.
"""
import json, os, re, sys

# ---- configuration -------------------------------------------------------
# Gate 2: exact @{...} interpolation bodies allowed unescaped in a GetItems $filter.
# Cmd num is quote-stripped upstream; Tag and Text_key are sanitised Composes.
FILTER_ALLOW = {
    "outputs('Tag')",
    "outputs('Text_key')",
    "outputs('Cmd')?['num']",
}
# Gate 2: interpolations that are pure clock arithmetic (no user data) are safe unescaped.
FILTER_ALLOW_RE = re.compile(r"add(Days|Hours|Minutes)\(utcNow\(\),-?\d+\)")
# Gate 3: this license tier refuses reads above 5,000 rows (live: InvalidPaginationPolicy).
PLAN_MAX_ROWS = 5000
# Gate 6: actions allowed to reference outputs('AI') directly.
AI_ALLOW = {"AI", "AI_guarded"}
SEND_OPS = {"SendEmailV2", "SendEmail", "SendMailV2", "SendEmailV3"}
WRITE_OPS = {"PostItem", "PatchItem"}
ESCAPE_MARK = ",'''','''''')"
HERE = os.path.dirname(os.path.abspath(__file__))


def _defn(d):
    return d["properties"]["definition"] if "properties" in d else d


def _op(a):
    i = a.get("inputs")
    if a.get("type") == "OpenApiConnection" and isinstance(i, dict):
        return (i.get("host") or {}).get("operationId")
    return None


def _params(a):
    i = a.get("inputs")
    return (i.get("parameters") or {}) if isinstance(i, dict) else {}


def walk(actions, anc=()):
    """Yield (name, action, ancestors(tuple of (name,type)), siblings dict)."""
    for n, a in actions.items():
        yield n, a, anc, actions
        if "actions" in a:
            yield from walk(a["actions"], anc + ((n, a.get("type")),))
        if "else" in a:
            yield from walk(a["else"].get("actions", {}), anc + ((n, a.get("type")),))


def interpolations(s):
    """Return bodies of every @{...} in s (quote- and nesting-aware)."""
    out, i = [], 0
    while True:
        i = s.find("@{", i)
        if i < 0:
            return out
        j, depth, inq = i + 2, 0, False
        while j < len(s):
            c = s[j]
            if c == "'":
                inq = not inq
            elif not inq:
                if c == "{":
                    depth += 1
                elif c == "}":
                    if depth == 0:
                        break
                    depth -= 1
            j += 1
        out.append(s[i + 2:j])
        i = j + 1


def _own_json(a):
    return json.dumps({k: v for k, v in a.items() if k not in ("actions", "else")})


def g_legacy(d1, d2):
    probs = []
    for tag, d in (("flow1", d1), ("flow2", d2)):
        for n, a, _, _ in walk(d["actions"]):
            t = a.get("type")
            if t in ("Query", "Select") and not str(a["inputs"]["from"]).startswith("@"):
                probs.append(f"{tag}.{n}: 'from' is not an expression")
            if t == "Foreach" and not str(a.get("foreach", "")).startswith("@"):
                probs.append(f"{tag}.{n}: foreach is not an expression")
            if _op(a) in WRITE_OPS and "item/Title" not in _params(a):
                probs.append(f"{tag}.{n}: SharePoint write without item/Title")
    return probs


def g1(d1, d2):
    trig = list(d1.get("triggers", {}).values())
    runs = ((trig[0].get("runtimeConfiguration") or {}).get("concurrency") or {}).get("runs") if trig else None
    return [] if runs == 1 else [f"trigger concurrency.runs is {runs!r}, expected 1"]


def _getitems(d):
    for n, a, _, _ in walk(d["actions"]):
        if _op(a) == "GetItems":
            yield n, a


def g2(d1, d2):
    probs = []
    for tag, d in (("flow1", d1), ("flow2", d2)):
        for n, a in _getitems(d):
            f = _params(a).get("$filter")
            if not isinstance(f, str):
                continue
            for frag in interpolations(f):
                if ESCAPE_MARK in frag and "replace(" in frag:
                    continue
                if frag.strip() in FILTER_ALLOW or FILTER_ALLOW_RE.fullmatch(frag.strip()):
                    continue
                probs.append(f"{tag}.{n}: unescaped interpolation @{{{frag}}}")
    return probs


def g3(d1, d2):
    probs = []
    for tag, d in (("flow1", d1), ("flow2", d2)):
        for n, a in _getitems(d):
            p = _params(a)
            if "$top" not in p:
                probs.append(f"{tag}.{n}: GetItems without $top")
            f = p.get("$filter")
            if isinstance(f, str) and re.fullmatch(r"\s*ID\s+gt\s+0\s*", f, re.I):
                probs.append(f"{tag}.{n}: unbounded 'ID gt 0' scan (blind past {PLAN_MAX_ROWS} rows on this plan)")
            top = p.get("$top")
            if isinstance(top, int) and top > PLAN_MAX_ROWS:
                probs.append(f"{tag}.{n}: $top {top} > plan max {PLAN_MAX_ROWS}")
            pp = ((a.get("runtimeConfiguration") or {}).get("paginationPolicy") or {}).get("minimumItemCount")
            if isinstance(pp, int) and pp > PLAN_MAX_ROWS:
                probs.append(f"{tag}.{n}: paginationPolicy {pp} > plan max {PLAN_MAX_ROWS} (InvalidPaginationPolicy)")
    return probs


def g4(d1, d2):
    probs, acts = [], d1["actions"]
    catches = [n for n, a in acts.items() if n == "Catch" and a.get("type") == "Scope"]
    if len(catches) != 1:
        probs.append(f"expected exactly one top-level Scope 'Catch', found {len(catches)}")
    else:
        ra = acts["Catch"].get("runAfter", {})
        if set(ra.keys()) != {"Try"} or set(ra.get("Try", [])) != {"Failed", "TimedOut"}:
            probs.append(f"Catch runAfter is {ra}, expected Try: [Failed, TimedOut]")
    for n, a, anc, _ in walk(acts):
        if _op(a) not in WRITE_OPS:
            continue
        names = [x[0] for x in anc]
        if n.startswith("Claim") or any(x.startswith("Claim") for x in names):
            continue
        if names[:1] in (["Try"], ["Catch"]):
            continue
        probs.append(f"{n}: SharePoint write outside Try (under {'/'.join(names) or 'top level'})")
    return probs


def g5(d1, d2):
    probs = []
    for n, a, _, _ in walk(d1["actions"]):
        op = _op(a)
        if op in SEND_OPS:
            probs.append(f"{n}: send-mail operation {op}")
        if op == "HttpRequest":
            uri = str(_params(a).get("Uri", ""))
            if "/sendMail" in uri or uri.rstrip().endswith("/send"):
                probs.append(f"{n}: HTTP send-mail Uri {uri}")
    return probs


AI_REF = re.compile(r"outputs\('AI'\)")


def g6(d1, d2):
    probs = []
    ai = [n for n, a, _, _ in walk(d1["actions"]) if _op(a) == "aibuilderpredict_customprompt"]
    if len(ai) != 1:
        probs.append(f"AI action appears {len(ai)} times ({ai}), expected 1")
    for n, a, _, _ in walk(d1["actions"]):
        if AI_REF.search(_own_json(a)) and n not in AI_ALLOW:
            probs.append(f"{n}: references outputs('AI') (must use outputs('AI_guarded'))")
    return probs


def g7(d1, d2):
    probs = []
    for tag, d in (("flow1", d1), ("flow2", d2)):
        for n, a, _, sib in walk(d["actions"]):
            for r in (a.get("runAfter") or {}):
                if r not in sib:
                    probs.append(f"{tag}.{n}: runAfter '{r}' is not a sibling")
    return probs


# substring(x,0,min(length(x),n)) FAILS the action when x is empty (live probe 2026-12-09: substring('',0,0),
# substring('abc',3,0) and substring('abc',3) all failed; take('',5) returned ''). Text cuts must use take().
CUT_RE = re.compile(r"substring\([^@]*?,\s*0\s*,\s*min\(\s*length\(")


def g9(d1, d2):
    probs = []
    for tag, d in (("flow1", d1), ("flow2", d2)):
        for n, a, _, _ in walk(d["actions"]):
            if CUT_RE.search(_own_json(a)):
                probs.append(f"{tag}.{n}: cuts text with substring(x,0,min(length(x),n)); use take(x,n)")
    return probs


GATES = [
    ("1 trigger concurrency=1", g1),
    ("2 GetItems filter escaping", g2),
    ("3 GetItems $top / plan row limit / no unbounded scan", g3),
    ("4 Try/Catch + writes inside Try", g4),
    ("5 no send-mail in flow 1", g5),
    ("6 AI single use / guarded reads", g6),
    ("7 runAfter siblings exist", g7),
    ("8 legacy (from/foreach/Title)", g_legacy),
    ("9 text cuts use take() (substring fails on empty text)", g9),
]


def g10(d4):
    """The sent-email flow gets the same rules as flow 1: one run at a time, escaped filters, bounded reads,
    every write inside Try, runAfter siblings, take() for text cuts."""
    empty = {"actions": {}, "triggers": {}}
    probs = []
    for fn in (g1, g4):
        probs += [f"sent: {x}" for x in fn(d4, empty)]
    for fn in (g2, g3, g7, g9):
        probs += [f"sent: {x}" for x in fn(d4, empty)]
    return probs


EXPR_MAX = 8192  # the platform refuses a single expression longer than this


def g12(defs):
    probs = []
    def scan(x, where):
        if isinstance(x, str):
            if len(x) > EXPR_MAX:
                probs.append(f"{where}: expression of {len(x)} characters (limit {EXPR_MAX})")
        elif isinstance(x, dict):
            for k, v in x.items():
                scan(v, where + "/" + k)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                scan(v, f"{where}[{i}]")
    for tag, d in defs:
        scan(d, tag)
    return probs


NEST_MAX = 8  # live 2026-12-09: "nested at level '9' which exceeds the maximum nesting limit of '8'" (top level = 0)


def _depth(actions, level=0):
    worst = []
    for n, a in actions.items():
        worst.append((level, n))
        if isinstance(a.get("actions"), dict):
            worst += _depth(a["actions"], level + 1)
        if isinstance(a.get("else"), dict) and isinstance(a["else"].get("actions"), dict):
            worst += _depth(a["else"]["actions"], level + 1)
        for c in (a.get("cases") or {}).values():
            worst += _depth(c.get("actions") or {}, level + 1)
        if isinstance(a.get("default"), dict):
            worst += _depth(a["default"].get("actions") or {}, level + 1)
    return worst


def g13(defs):
    probs = []
    for tag, d in defs:
        deep = [(l, n) for l, n in _depth(d["actions"]) if l > NEST_MAX]
        if deep:
            probs.append(f"{tag}: actions nested at level {max(l for l, _ in deep)} (limit {NEST_MAX}): " + ", ".join(n for _, n in deep[:6]))
    return probs


# Gate 14 (Feathers, "lean on the compiler"): flow JSON has no compiler, so this pass is ours. Every reference must
# resolve: outputs/body/actions/result('X') name an action or trigger of the same flow, items('X') an enclosing
# Foreach, iterationIndexes('X') an enclosing Until, variables('v') an initialized variable; action names are unique
# in the whole flow (the platform keys runs by name). A rename that misses one use is caught here, not at deploy.
_REF = re.compile(r"\b(outputs|body|actions|result|items|iterationIndexes|variables)\(\s*'([^']*)'\s*\)")


def _tree(actions, anc=()):
    for n, a in actions.items():
        yield n, a, anc
        subs = []
        if isinstance(a.get("actions"), dict):
            subs.append(a["actions"])
        if isinstance(a.get("else"), dict) and isinstance(a["else"].get("actions"), dict):
            subs.append(a["else"]["actions"])
        for c in (a.get("cases") or {}).values():
            subs.append(c.get("actions") or {})
        if isinstance(a.get("default"), dict):
            subs.append(a["default"].get("actions") or {})
        for sub in subs:
            yield from _tree(sub, anc + ((n, a.get("type")),))


def g14(defs):
    probs = []
    for tag, d in defs:
        nodes = list(_tree(d["actions"]))
        names = [n for n, _, _ in nodes]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            probs.append(f"{tag}: action names used twice: " + ", ".join(dupes[:6]))
        known = set(names) | set((d.get("triggers") or {}).keys())
        variables = {v.get("name") for _, a, _ in nodes if a.get("type") == "InitializeVariable"
                     for v in ((a.get("inputs") or {}).get("variables") or [])}
        for where, blob, anc in [(f"trigger {t}", json.dumps(x), ()) for t, x in (d.get("triggers") or {}).items()] + \
                                [(n, _own_json(a), anc) for n, a, anc in nodes]:
            for fn, ref in _REF.findall(blob):
                if fn == "variables":
                    bad = ref not in variables
                elif fn == "items":
                    bad = ref not in {an for an, at in anc if at == "Foreach"}
                elif fn == "iterationIndexes":
                    bad = ref not in {an for an, at in anc if at == "Until"}
                else:
                    bad = ref not in known
                if bad:
                    probs.append(f"{tag}.{where}: {fn}('{ref}') does not resolve")
    return probs


# Gate 15 (live probe 2026-12-09, registers/cloud_behaviors.json CA1): createArray() with no arguments FAILS in the
# cloud. It hid in fallbacks (coalesce(x, createArray()), if(ok, x, createArray())) that only run when data is missing,
# so normal runs never showed it. An empty array is written json('[]').
_EMPTY_CA = re.compile(r"createArray\(\s*\)")


def g15(defs):
    probs = []
    for tag, d in defs:
        for n, a, _ in _tree(d["actions"]):
            if _EMPTY_CA.search(_LIT_STR.sub("''", _own_json(a))):
                probs.append(f"{tag}.{n}: createArray() with no arguments (fails in the cloud; use json('[]'))")
    return probs


_LIT_STR = re.compile(r"'(?:[^']|'')*'")


def check(defn1, defn2, defn4=None, defn5=None):
    d1, d2 = _defn(defn1), _defn(defn2)
    res = []
    for name, fn in GATES:
        p = fn(d1, d2)
        res.append((name, not p, "ok" if not p else "; ".join(p)))
    if defn4 is not None:
        p = g10(_defn(defn4))
        res.append(("10 sent-email flow (1,2,3,4,7,9 applied to it)", not p, "ok" if not p else "; ".join(p)))
    if defn5 is not None:
        p = [x.replace("sent: ", "backfill: ", 1) for x in g10(_defn(defn5))]
        res.append(("11 backfill flow (1,2,3,4,7,9 applied to it)", not p, "ok" if not p else "; ".join(p)))
    p = g12([(t, _defn(x)) for t, x in (("flow1", defn1), ("flow2", defn2), ("flow4", defn4), ("flow5", defn5)) if x is not None])
    res.append(("12 every expression under the platform's 8,192-character limit", not p, "ok" if not p else "; ".join(p)))
    p = g13([(t, _defn(x)) for t, x in (("flow1", defn1), ("flow2", defn2), ("flow4", defn4), ("flow5", defn5)) if x is not None])
    res.append(("13 action nesting within the platform's limit of 8", not p, "ok" if not p else "; ".join(p)))
    p = g14([(t, _defn(x)) for t, x in (("flow1", defn1), ("flow2", defn2), ("flow4", defn4), ("flow5", defn5)) if x is not None])
    res.append(("14 every reference resolves and action names are unique", not p, "ok" if not p else "; ".join(p[:8]) + (f" (+{len(p) - 8} more)" if len(p) > 8 else "")))
    p = g15([(t, _defn(x)) for t, x in (("flow1", defn1), ("flow2", defn2), ("flow4", defn4), ("flow5", defn5)) if x is not None])
    res.append(("15 no createArray() without arguments (it fails in the cloud)", not p, "ok" if not p else "; ".join(p[:6])))
    return res


def main(argv):
    f1 = argv[0] if len(argv) > 0 else os.path.join(HERE, "out", "process_email.clientdata.json")
    f2 = argv[1] if len(argv) > 1 else os.path.join(HERE, "out", "daily_check.clientdata.json")
    f4 = argv[2] if len(argv) > 2 else os.path.join(HERE, "out", "process_sent.clientdata.json")
    f5 = argv[3] if len(argv) > 3 else os.path.join(HERE, "out", "backfill.clientdata.json")
    res = check(json.load(open(f1)), json.load(open(f2)), json.load(open(f4)) if os.path.exists(f4) else None,
                json.load(open(f5)) if os.path.exists(f5) else None)
    for name, ok, det in res:
        print(f"{'PASS' if ok else 'FAIL'}  gate {name}: {det}")
    return 0 if all(ok for _, ok, _ in res) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
