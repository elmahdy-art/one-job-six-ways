"""Settings shared by every version. Change the model in .env, not in code."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
FIXTURES = COMMON / "fixtures"


def _load_env(path: Path) -> None:
    """Tiny .env reader so the shared core needs no extra package."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env(ROOT / ".env")
OUTPUT = Path(os.getenv("JOBSEARCH_OUTPUT", str(ROOT / "output")))  # the mock tests write elsewhere
try:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252
except Exception:
    pass

# ---- the model (same one for every framework, so the comparison is fair)
PROVIDER = os.getenv("JOBSEARCH_PROVIDER", "anthropic")  # anthropic | openai
MODEL = os.getenv("JOBSEARCH_MODEL", "claude-opus-5-5")
MAX_TOKENS = int(os.getenv("JOBSEARCH_MAX_TOKENS", "16000"))  # thinking counts toward this, keep it roomy

# ---- the candidate. Sam Rivera and Sam's rules are invented for the demo, like every employer in the fixtures.
# Put your own details here.
CANDIDATE = "Sam Rivera, a graphic designer (publications and brand systems)"
HOME = "Washington, DC"
COMMUTE = "about 15 miles"     # on site and hybrid jobs further out than this fail the location gate
SALARY_FLOOR = 80_000          # yearly; a posted range passes when its top reaches the floor

# ---- run settings
FIXTURE_CUT = "2026-09-28"     # the fictional postings are dated around this day
