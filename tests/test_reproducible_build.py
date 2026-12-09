"""The generator is a pure function of config.json + vocab.json (Feathers: hidden inputs such as the clock, random
values or set/dict order make builds unrepeatable and untestable). Builds twice with different hash seeds and
requires every generated file to be byte-identical, and no build-time date in the output.
Run: python3 tests/test_reproducible_build.py"""
import glob, hashlib, os, subprocess, sys, time, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(ROOT)

def build(seed):
    t0 = time.time() - 1
    r = subprocess.run(["python3", "build_flows.py"], env=dict(os.environ, PYTHONHASHSEED=str(seed)), capture_output=True, text=True)
    if r.returncode:
        print("FAIL build: " + r.stderr[-300:]); sys.exit(1)
    files = sorted(f for f in glob.glob("out/*") if os.path.isfile(f) and os.path.getmtime(f) >= t0)
    return {f: hashlib.sha256(open(f, "rb").read()).hexdigest() for f in files}

a, b = build(1), build(2)
bad = [f for f in a if a.get(f) != b.get(f)] + [f for f in b if f not in a]
today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
dated = [f for f in a if today in open(f, encoding="utf-8", errors="ignore").read() and f.endswith(".json")]
if not a:
    print("FAIL no generated files seen"); sys.exit(1)
for f in bad: print("FAIL differs between builds: " + f)
for f in dated: print(f"FAIL contains today's date ({today}): {f}")
print(("FAIL" if bad or dated else "PASS") + f" reproducible build: {len(a)} generated files identical across hash seeds")
sys.exit(1 if bad or dated else 0)
