"""Gate over registers/bugs.json and registers/features.json, checked against LIVE_TEST_LOG.md and release.py.

Bugs (Agans: "if you didn't fix it, it ain't fixed"; fix the class, not the instance):
  * every live-log row whose Result reports a failure (fail, refused, found bug, now fixed) is cited by a bug entry,
    so a new live failure cannot be forgotten;
  * every bug's checks exist (the file, and the marker text in it, or the case id in the cloud register), and each
    check is run by a release gate (a platform limit may instead point at the script that works around it).
Features (Freeman & Pryce: a feature is "in progress" until it passes end to end on the real system):
  * every live row a feature cites exists and its Result says PASS;
  * a feature with no live row is listed as in progress; --strict (release.py --package) fails on it.
Run: python3 check_registers.py [--strict]"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FAILED = re.compile(r"fail|refused|found bug|now fixed", re.I)


def log_rows(text):
    rows = {}
    for line in text.splitlines():
        m = re.match(r"\|\s*(\d+)\s*\|([^|]*)\|([^|]*)\|", line)
        if m:
            rows[int(m.group(1))] = {"test": m.group(2).strip(), "result": m.group(3).strip()}
    return rows


def check(bugs, features, log_text, release_text, read, strict=False):
    """read(path) -> file text or None. Returns (problems, notes)."""
    probs, notes = [], []
    rows = log_rows(log_text)
    cited = {b.get("live_row") for b in bugs["bugs"]}
    for n, r in sorted(rows.items()):
        if FAILED.search(r["result"]) and n not in cited:
            probs.append(f"live row {n} ({r['test'][:50]}) reports a failure but no bug in registers/bugs.json cites it")
    for b in bugs["bugs"]:
        if b.get("live_row") not in rows:
            probs.append(f"{b['id']}: live row {b.get('live_row')} is not in LIVE_TEST_LOG.md")
        if not b.get("caught_by"):
            probs.append(f"{b['id']}: no check catches this bug's class")
        for c in b.get("caught_by", []):
            text = read(c["file"])
            if text is None:
                probs.append(f"{b['id']}: {c['file']} does not exist"); continue
            if "case" in c:
                if c["case"] not in {x["id"] for x in json.loads(text)["cases"]}:
                    probs.append(f"{b['id']}: case {c['case']} is not in {c['file']}")
                runner = "cloud_behaviors.py"
            else:
                if c["marker"] not in text:
                    probs.append(f"{b['id']}: '{c['marker']}' not found in {c['file']}")
                runner = c["file"]
            if runner not in release_text and not str(b.get("kind", "")).startswith("platform limit"):
                probs.append(f"{b['id']}: {runner} is not run by any release gate")
    for f in features["features"]:
        for n in f.get("live_rows", []):
            if n not in rows:
                probs.append(f"feature {f['id']}: live row {n} is not in LIVE_TEST_LOG.md")
            elif not (re.search(f["pass_pattern"], rows[n]["result"]) if f.get("pass_pattern") else "PASS" in rows[n]["result"]):
                probs.append(f"feature {f['id']}: live row {n} does not say {'PASS' if not f.get('pass_pattern') else repr(f['pass_pattern'])} ({rows[n]['result'][:40]})")
        if not f.get("live_rows"):
            (probs if strict else notes).append(f"feature {f['id']} ({f['name']}) has no live evidence yet: in progress")
    return probs, notes


def main(argv):
    def read(p):
        p = os.path.join(HERE, p)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else None
    bugs = json.loads(read("registers/bugs.json")); features = json.loads(read("registers/features.json"))
    probs, notes = check(bugs, features, read("LIVE_TEST_LOG.md"), read("release.py"), read, "--strict" in argv)
    for n in notes:
        print("note: " + n)
    for p in probs:
        print("FAIL " + p)
    done = sum(1 for f in features["features"] if f.get("live_rows"))
    print(f"{'FAIL' if probs else 'PASS'} registers: {len(bugs['bugs'])} live bugs each caught by a gate; "
          f"{done}/{len(features['features'])} features verified live")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
