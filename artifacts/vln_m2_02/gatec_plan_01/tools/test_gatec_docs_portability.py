"""R5 portability test: the docs checker must not depend on cwd or a machine path.

Runs check_gatec_docs.py from:
  1. the repository root,
  2. a temporary working directory with the script's absolute path,
  3. the same temporary cwd with an explicit --repo-root.
Asserts exit code 0 and identical output for all three.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
CHECKER = TOOLS / "check_gatec_docs.py"
D = TOOLS.parent
REPO_ROOT = D.parents[2]


def run(cwd: Path, extra: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(CHECKER), *(extra or [])],
                          cwd=str(cwd), capture_output=True, text=True, timeout=180)


results: list[tuple[str, bool, str]] = []


def record(name: str, proc: subprocess.CompletedProcess[str], ok: bool) -> None:
    results.append((name, ok, proc.stdout + proc.stderr))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: rc={proc.returncode}")


a = run(REPO_ROOT)
record("checker from repository root", a, a.returncode == 0)
with tempfile.TemporaryDirectory() as td:
    b = run(Path(td))
    record("checker from a different cwd", b, b.returncode == 0)
    c = run(Path(td), ["--repo-root", str(REPO_ROOT)])
    record("checker with explicit --repo-root", c, c.returncode == 0)
    same = (a.stdout == b.stdout == c.stdout)
    print(f"{'PASS' if same else 'FAIL'}  identical output across working directories")
    if not same:
        results.append(("identical output", False, ""))

failed = [n for n, ok, _ in results if not ok]
print()
print(f"RESULT: {len(results) - len(failed)}/{len(results)} portability checks passed")
if failed:
    print("FAILED:", failed)
    for name, ok, out in results:
        if not ok:
            print(f"--- {name} output ---")
            print(out[-2000:])
raise SystemExit(0 if not failed else 1)
