"""One release command. Runs every gate in order and stops at the first failure; builds nothing unless all pass.
Usage: python3 release.py            (gates only)
       python3 release.py --package  (gates, then the importable solution zip)"""
import os, subprocess, sys
GOLD = {"EIT_CONFIG": "tests/golden_config.json", "EIT_OUT": "out/golden_build",
        "GOLDEN_FLOW": "out/golden_build/process_email.clientdata.json"}

GATES = [
    ("generate flows", ["python3", "build_flows.py"]),
    ("reproducible build (same inputs, same bytes)", ["python3", "tests/test_reproducible_build.py"]),
    ("due-date rules", ["python3", "due_date_rules.py"]),
    ("expression evaluator tests", ["python3", "tests/test_expr_eval.py"]),
    ("build flows from the frozen golden config", ["python3", "build_flows.py"], GOLD),
    ("golden lint", ["python3", "golden_lint.py"], GOLD),
    ("reference rules on golden set", ["python3", "tests/test_rules.py"], GOLD),
    ("golden check (real flow expressions: parity + correctness)", ["python3", "golden_check.py"], GOLD),
    ("thread-key parity + planted mutations", ["python3", "tests/test_thread_key.py"]),
    ("attachment plan parity + planted mutations", ["python3", "tests/test_attachment_plan.py"]),
    ("follow-up rule (who owes the next email) + planted mutations", ["python3", "tests/test_followups.py"]),
    ("follow-up flow expressions = rule (flows 1 and 4) + planted mutations", ["python3", "tests/test_followups_flow.py"]),
    ("backfill flow expressions = rule + planted mutations", ["python3", "tests/test_backfill_flow.py"]),
    ("client list + context sheet expressions = rule + planted mutations", ["python3", "tests/test_context_flow.py"]),
    ("build context importer", ["python3", "make_context_import.py"]),
    ("context importer: CSV rules, rules.py parity, planted mutations", ["node", "tests/test_import_context.js"]),
    ("definition gates", ["python3", "check_definitions.py"]),
    ("live-bug classes (each fixed live bug has an offline check) + planted mutations", ["python3", "tests/test_bug_classes.py"]),
    ("cloud-behaviour register (expr_eval agrees with what the cloud did)", ["python3", "cloud_behaviors.py"]),
    ("bug and feature registers (every live failure has a gate; features cite live evidence)", ["python3", "check_registers.py"]),
    ("register gate controls", ["python3", "tests/test_registers.py"]),
    ("definition gate controls", ["python3", "tests/test_check_definitions.py"]),
    ("index plan (every filtered column indexed, <=20 per list)", ["python3", "make_indexes.py"]),
    ("build ledger checker", ["python3", "make_verify.py"]),
    ("ledger checker tests + controls", ["node", "tests/run_verify_tests.js"]),
]

def main():
    os.makedirs("out/golden_build", exist_ok=True)
    for name, cmd, *env in GATES:
        r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env[0] if env else {})})
        tail = (r.stdout.strip().splitlines() or [""])[-1][:150]
        print(f"{'PASS' if r.returncode == 0 else 'FAIL'}  {name}  | {tail}")
        if r.returncode != 0:
            print(r.stdout[-2000:], r.stderr[-2000:])
            print("RELEASE BLOCKED: fix the failing gate. Nothing was packaged.")
            return 1
    if "--package" in sys.argv:
        import json
        if json.load(open("config.json")).get("test_hooks"):
            print("RELEASE BLOCKED: config.json test_hooks is true (fault injection). Set it false to package.")
            return 1
        # Packaging needs live proof, not only offline gates (Freeman & Pryce: a feature is "in progress" until it
        # passes end to end; Agans: the stand-in must be checked against the real thing).
        for cmd in (["python3", "cloud_behaviors.py", "--strict"], ["python3", "check_registers.py", "--strict"]):
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode:
                print(r.stdout[-1500:]); print("RELEASE BLOCKED: " + " ".join(cmd[1:]) + " needs live evidence first."); return 1
        built = open("out/process_email.clientdata.json").read()
        if "Fault_hook" in built or "fault-injection" in built:
            print("RELEASE BLOCKED: the built flow still contains the fault hook.")
            return 1
        r = subprocess.run(["python3", "build_template.py"], capture_output=True, text=True)
        print(r.stdout.strip())
        if r.returncode != 0:
            print(r.stderr); return 1
    print("RELEASE OK: every gate passed.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
