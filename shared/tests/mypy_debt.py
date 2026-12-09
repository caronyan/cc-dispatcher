"""Type check shared/scripts with mypy against mypy_debt.json: a file may have at most the errors recorded
for it (none for a file not listed). Fewer than recorded: lower its number in mypy_debt.json."""
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEBT = Path(__file__).with_name("mypy_debt.json")

r = subprocess.run([sys.executable, "-m", "mypy", "--ignore-missing-imports", "--no-error-summary", "shared/scripts"],
                   cwd=ROOT, capture_output=True, text=True)
errors = [l for l in r.stdout.splitlines() if ": error:" in l]
found = Counter(l.split(":", 1)[0] for l in errors)
debt = json.loads(DEBT.read_text())
bad = False
for f in sorted(set(found) | set(debt)):
    have, allowed = found.get(f, 0), debt.get(f, 0)
    if have > allowed:
        bad = True
        print(f"{f}: {have} type errors, {allowed} allowed. Fix the new ones:")
        print("\n".join("  " + l for l in errors if l.startswith(f + ":")))
    elif have < allowed:
        bad = True
        print(f"{f}: {have} type errors, {allowed} recorded. Lower its number in {DEBT.relative_to(ROOT)} to {have}.")
print("MYPY_DEBT=" + ("over" if bad else "ok"), sum(found.values()))
sys.exit(1 if bad else 0)
