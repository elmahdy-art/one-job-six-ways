"""Free plumbing test: run every version against the mock Claude API and check the reports against the
answer key in README.md. No API key, no cost. Run it after any change or library update:

    python tests/test_all.py                 # everything except n8n
    python tests/test_all.py langgraph       # one

Reports go to output/mock/<framework>/, apart from real runs.
"""
import datetime
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import mock_claude  # noqa: E402

RUNS = {"no-model": "00_no_model/sweep_no_model.py", "langchain": "01_langchain/sweep_chain.py",
        "langgraph": "02_langgraph/sweep_graph.py", "crewai": "03_crewai/sweep_crew.py",
        "autogen": "04_autogen/sweep_team.py", "streamlit": "tests/test_streamlit.py"}
EXPECT_MAIN = ["Harbor Policy Institute", "Ledgerline Health", "Riverbend Press"]
EXPECT_BRIDGE = ["Northgate Creative Staffing", "Pagewell Learning"]
EXPECT_DISCARD = {"craft": ["Brightfield University", "Quillmark Tutoring"], "travel": ["Meridian Analytics Group"],
                  "clearance": ["Tidewater Analytics"]}


def section(text: str, start: str, end: str) -> str:
    a = text.find(start)
    b = text.find(end, a + 1) if a >= 0 else -1
    return text[a:b if b > 0 else None] if a >= 0 else ""


def check(framework: str, out: Path) -> list[str]:
    day = datetime.date.today().isoformat()
    folder = out / "fixtures" / framework
    main, bridge = folder / f"SWEEP-{day}.md", folder / f"BRIDGE-SWEEP-{day}.md"
    if not (main.exists() and bridge.exists()):
        return ["one or both reports missing"]
    m, b = main.read_text(encoding="utf-8"), bridge.read_text(encoding="utf-8")
    problems = []
    if framework == "no-model":
        return [] if "Queued, not read" in m else ["no-model report lists no queue"]
    # "\n## 2." and not "## 2.": the job headings "### 2. ..." contain "## 2." too
    act = section(m, "\n## 1. ACT NOW", "\n## 2.")
    problems += [f"main missing {x}" for x in EXPECT_MAIN if x not in act]
    problems += [f"bridge missing {x}" for x in EXPECT_BRIDGE if x not in section(b, "\n## 1.", "\n## 2.")]
    gone = section(m, "\n## 5.", "\n## 6.")
    for gate, names in EXPECT_DISCARD.items():
        problems += [f"{gate} discard missing {x}" for x in names if x not in section(gone, f"**{gate}**", "\n\n")]
    # rejects that arrive only through the LinkedIn alert must reach the buckets too
    problems += [f"bucket listing missing {x}" for x in ("Kestrel Federal Group", "Lumen Studio") if x not in gone]
    if "INTERVIEW STAGE" not in m:
        problems.append("Northfield interview not in the pipeline")
    if "**answered**" not in m:
        problems.append("rechecks did not run")
    return problems


def main():
    picked = sys.argv[1:] or list(RUNS)
    out = ROOT / "output" / "mock"
    url = mock_claude.serve()
    env = {**os.environ, "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_URL": url,
           "ANTHROPIC_API_KEY": "mock-key-not-real", "JOBSEARCH_PROVIDER": "anthropic", "JOBSEARCH_MODEL": "claude-opus-5-5",
           "JOBSEARCH_OUTPUT": str(out), "CREWAI_DISABLE_TELEMETRY": "true", "OTEL_SDK_DISABLED": "true",
           "CREWAI_TRACING_ENABLED": "false", "PYTHONIOENCODING": "utf-8"}
    verdicts = {}
    for fw in picked:
        before = len(mock_claude.LOG)
        # the plain Python version promises to need no key, so it runs without one
        run_env = {k: v for k, v in env.items() if fw != "no-model" or k != "ANTHROPIC_API_KEY"}
        run = subprocess.run([sys.executable, str(ROOT / RUNS[fw]), "--yes"], cwd=ROOT, env=run_env, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=600)
        calls = mock_claude.LOG[before:]
        log = out / f"{fw}-console.txt"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(run.stdout + "\n--- stderr ---\n" + run.stderr, encoding="utf-8")
        problems = ([f"exit code {run.returncode}: " + run.stderr.strip().splitlines()[-1][:200]] if run.returncode else [])
        problems += check(fw, out) if not run.returncode else []
        rejected = Counter(c["problem"] for c in calls if c["status"] == 400)
        replays = Counter(c["replayed_thinking"] for c in calls if c["replayed_thinking"] is not None)
        verdicts[fw] = not problems
        print(f"\n== {fw}: {'PASS' if not problems else 'FAIL'}  ({len(calls)} model calls, "
              f"{sum(c['chars'] for c in calls):,} characters sent; console in {log.name})")
        for p in problems:
            print("   -", p)
        for reason, n in rejected.items():
            print(f"   - mock rejected {n} call(s): {reason}")
        if replays:
            print(f"   - tool-use turns sent back WITH thinking blocks: {replays.get(True, 0)}, without: {replays.get(False, 0)}")
    print("\n" + ", ".join(f"{k} {'PASS' if v else 'FAIL'}" for k, v in verdicts.items()))
    sys.exit(0 if all(verdicts.values()) else 1)


if __name__ == "__main__":
    main()
