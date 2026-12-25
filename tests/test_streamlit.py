"""Headless test of the Streamlit app with Streamlit's own AppTest: it clicks the buttons the way you would
in the browser. test_all.py starts the mock Claude API and runs this file, then checks the saved reports.

Order matters: the declined run comes first, because the approved run must be the one whose reports stay
on disk for test_all.py to check."""
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "05_streamlit_app" / "app.py"


def fail_on_error(at, where: str) -> None:
    if at.exception or at.error:
        print(f"FAILED after {where}:", [e.value for e in at.exception] + [e.value for e in at.error])
        sys.exit(1)


def expect(at, where: str, wanted: dict) -> None:
    shown = {m.label: m.value for m in at.metric}
    print(f"{where} metrics:", shown)
    wrong = {k: (shown.get(k), v) for k, v in wanted.items() if shown.get(k) != v}
    if wrong:
        print(f"FAILED: {where} metrics (shown, expected):", wrong)
        sys.exit(1)


at = AppTest.from_file(str(APP), default_timeout=600)
at.run()
fail_on_error(at, "opening the page")

# 1. Run sweep, then Decline: nothing is read; 4 set aside (1 precheck, 1 fed, 1 wrong, 1 far)
at.button(key="run").click().run()
fail_on_error(at, "Run sweep")
print("cost gate shows:", [m.value for m in at.metric])
at.button(key="decline").click().run()
fail_on_error(at, "Decline")
expect(at, "declined", {"Act now": "0", "Set aside": "4"})

# 2. Start over, Run sweep, Approve and run. The answer key: 3 main, 2 bridge, 10 set aside
#    (4 by the model, 1 precheck, 2 fed, 1 wrong, 2 far), 3 pipeline changes
at.sidebar.button[0].click().run()
at.button(key="run").click().run()
at.button(key="approve").click().run()
fail_on_error(at, "Approve and run")
print("headline:", [i.value for i in at.info if "Demo mode" not in i.value])
expect(at, "approved", {"Act now": "3", "Bridge": "2", "Set aside": "10", "Pipeline changes": "3"})

# pay must reach Streamlit with its dollar signs escaped, or "$82,000 to $96,000" renders as maths
captions = " ".join(c.value for c in at.caption)
if "\\$82,000 to \\$96,000" not in captions:
    print("FAILED: pay range not escaped for Streamlit:", captions[:300])
    sys.exit(1)
