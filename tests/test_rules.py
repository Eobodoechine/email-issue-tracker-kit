"""Run rules.process over every golden fixture and compare the 'expected' keys.
known_failure fixtures must FAIL (an unexpected pass is reported); exit non-zero on any unexpected result."""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import rules  # noqa: E402


def compare(expected, actual):
    diffs = []
    for k, v in expected.items():
        if k == "notes_contains":
            notes = actual.get("notes", "")
            for s in v:
                if s not in notes:
                    diffs.append("notes missing %r (notes=%r)" % (s, notes))
        elif actual.get(k) != v:
            diffs.append("%s: expected %r got %r" % (k, v, actual.get(k)))
    return diffs


def unit_checks():
    """Section 9 has no fixture field, so check it directly."""
    errs = []
    me = "pat@example.com"
    mk = lambda i, st, who, mod: {"IssueKey": i, "Status": st, "RequesterEmail": who, "Modified": mod}
    issues = [mk("ISS-1", "Resolved", me, "2026-01-01"), mk("ISS-2", "Open", me, "2026-12-01"),
              mk("ISS-3", "Closed", "other@example.com", "2026-12-02")] + \
             [mk("ISS-%d" % (10 + n), "Closed", me, "2026-02-%02d" % (n + 1)) for n in range(6)]
    got = [i["IssueKey"] for i in rules.past_issues(me, issues)]
    if got != ["ISS-15", "ISS-14", "ISS-13", "ISS-12", "ISS-11"]:
        errs.append("past_issues scoping/order/top: %r" % got)
    return errs


def main():
    files = sorted(glob.glob(os.path.join(ROOT, "golden", "*.json")))
    per_slice, unexpected, unexpected_pass, known_fail_ok = {}, [], [], 0
    for p in files:
        fx = json.load(open(p, encoding="utf-8"))
        diffs = compare(fx["expected"], rules.process(fx))
        kf = fx.get("known_failure", False)
        for s in fx["slices"]:
            c = per_slice.setdefault(s, [0, 0, 0])  # pass, known-fail(failing as expected), total
            c[2] += 1
            if not diffs and not kf:
                c[0] += 1
            elif diffs and kf:
                c[1] += 1
        if diffs and not kf:
            unexpected.append((fx["id"], diffs))
        elif not diffs and kf:
            unexpected_pass.append(fx["id"])
        elif diffs and kf:
            known_fail_ok += 1
    unit = unit_checks()
    print("%-14s %5s %10s %6s" % ("slice", "pass", "known-fail", "total"))
    for s, (a, b, t) in sorted(per_slice.items()):
        print("%-14s %5d %10d %6d" % (s, a, b, t))
    for fid, d in unexpected:
        print("FAIL", fid)
        for x in d:
            print("    ", x)
    for fid in unexpected_pass:
        print("UNEXPECTEDLY PASSING (known_failure):", fid)
    for u in unit:
        print("FAIL unit:", u)
    print("fixtures %d, known failures (failing as expected) %d, unexpected failures %d, unexpectedly passing %d, unit failures %d"
          % (len(files), known_fail_ok, len(unexpected), len(unexpected_pass), len(unit)))
    return 1 if (unexpected or unexpected_pass or unit) else 0


if __name__ == "__main__":
    sys.exit(main())
