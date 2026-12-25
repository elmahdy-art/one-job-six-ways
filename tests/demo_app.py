"""Free demo of the Streamlit app: starts the mock Claude API, then the app pointed at it. No key, no cost.
The answers come from the fixtures' answer key, so this shows how the page works, not how a model judges.

    python tests/demo_app.py

Then open http://localhost:8501. Stop it with Ctrl+C. Reports go to output/mock/fixtures/streamlit/.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import mock_claude  # noqa: E402

url = mock_claude.serve()
env = {**os.environ, "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_URL": url,
       "ANTHROPIC_API_KEY": "mock-key-not-real", "JOBSEARCH_PROVIDER": "anthropic", "JOBSEARCH_MODEL": "claude-opus-5-5",
       "JOBSEARCH_OUTPUT": str(ROOT / "output" / "mock"), "JOBSEARCH_DEMO": "1"}
try:
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(ROOT / "05_streamlit_app" / "app.py"),
                    "--server.port", "8501", "--server.address", "localhost", "--server.headless", "true"],
                   cwd=ROOT, env=env)
except KeyboardInterrupt:
    pass
