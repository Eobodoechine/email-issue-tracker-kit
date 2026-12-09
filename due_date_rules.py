"""The due-date rules the flow applies, written once in Python so they can be tested.
build_flows.py generates the Power Automate expressions for the same rules (Due_shape, Due_valid, Due)."""
from datetime import datetime, timedelta, date

def flow_due(raw, received_iso):
    raw = (raw or "").strip()
    shape = len(raw) == 10 and all(raw[i].isdigit() for i in (0, 1, 2, 3, 5, 6, 8, 9)) and raw[4] == "-" and raw[7] == "-"
    safe = raw if shape else "2000-01-01"
    y, mo, d = int(safe[0:4]), int(safe[5:7]), int(safe[8:10])
    mo_c = min(max(mo, 1), 12)
    maxd = (29 if y % 4 == 0 else 28) if mo_c == 2 else int("312831303130313130313031"[(mo_c - 1) * 2:(mo_c - 1) * 2 + 2])
    valid = shape and 1 <= mo <= 12 and 1 <= d <= maxd
    if not valid:
        return None
    recv = datetime.fromisoformat(received_iso.replace("Z", "+00:00")).replace(tzinfo=None)
    due = datetime(y, mo, d)
    return safe if recv - timedelta(days=1) <= due <= recv + timedelta(days=400) else None

CASES = [  # (AI value, expected)  -- email received 2026-12-09T06:53:00Z
    ("2026-12-10", "2026-12-10"), ("2026-12-09", "2026-12-09"), ("2026-12-08", None),
    ("", None), (None, None), ("12/10/2026", None), ("2026-13-01", None), ("2026-02-30", None),
    ("2028-02-29", None), ("2027-02-29", None), ("2026-12-32", None), ("20261210xx", None),
    ("2027-12-31", "2027-12-31"), ("2028-01-20", None), (" 2026-12-11 ", "2026-12-11"), ("2026-04-31", None),
]
if __name__ == "__main__":
    bad = [(raw, exp, flow_due(raw, "2026-12-09T06:53:00Z")) for raw, exp in CASES if flow_due(raw, "2026-12-09T06:53:00Z") != exp]
    print("due-date rules:", "PASS" if not bad else f"FAIL {bad}", f"({len(CASES)} cases)")
    raise SystemExit(1 if bad else 0)
