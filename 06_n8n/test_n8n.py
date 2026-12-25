"""Free test of the n8n version: run the workflow once through its test webhook (fixtures, auto-approved,
Claude node on the mock credential) and check both reports against the README's answer key.

Needs start-n8n.ps1 running (n8n, the step service and the mock). Costs nothing: test runs always go to
the "Mock Claude (free tests)" node, whatever credential you put on the Claude node.

    python 06_n8n\\test_n8n.py

Reports go to output/mock/fixtures/n8n/, apart from real runs, like tests/test_all.py.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_all import check  # noqa: E402  (the same answer-key check the other versions pass)

N8N = os.getenv("JOBSEARCH_N8N_URL", "http://localhost:5678")  # where n8n is running
CHECKS = {"n8n": f"{N8N}/healthz", "step service": "http://127.0.0.1:8765/health", "mock Claude": "http://127.0.0.1:8792/calls"}
HOOK = f"{N8N}/webhook/job-sweep-test?test=yes"


def mock_totals() -> dict:
    """Calls answered and characters read by the mock since it started."""
    with urllib.request.urlopen("http://127.0.0.1:8792/calls", timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5):
            return True
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    down = [name for name, url in CHECKS.items() if not up(url)]
    if down:
        sys.exit(f"Not running: {', '.join(down)}. Start them with: pwsh -File 06_n8n\\start-n8n.ps1")
    print("Running the workflow through its test webhook (fixtures, mock Claude)...")
    before = mock_totals()
    with urllib.request.urlopen(HOOK, timeout=900) as r:
        reply = json.loads(r.read().decode("utf-8") or "{}")
    print(json.dumps({k: reply.get(k) for k in ("approved", "headline", "act_now", "main_report", "bridge_report")},
                     indent=1, ensure_ascii=False))
    after = mock_totals()
    problems = check("n8n", ROOT / "output" / "mock")
    print("\n== n8n: " + ("PASS" if not problems else "FAIL")
          + f"  ({after['calls'] - before['calls']} model calls, {after['chars'] - before['chars']:,} characters sent)")
    for p in problems:
        print("   -", p)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
