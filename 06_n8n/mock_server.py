"""The free mock Claude API on a fixed port (8792), for the n8n version.

The workflow's Claude node starts on the "Mock Claude (free test)" credential, whose base URL points here.
The mock is tests/mock_claude.py: it answers from the README's answer key and refuses what
Claude Opus 5.5 refuses. Each call is printed, so you can watch n8n's requests arrive. start-n8n.ps1 starts it.

    python 06_n8n\\mock_server.py
"""
import http.server
import os
import sys
import time
from pathlib import Path

# Python's default lets a second copy share the port on Windows; refuse instead, so a stale mock shows up.
http.server.ThreadingHTTPServer.allow_reuse_address = False

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import mock_claude  # noqa: E402

PORT = int(os.getenv("JOBSEARCH_MOCK_PORT", "8792"))


class PrintingLog(list):
    """The mock appends one entry per request; print it as it lands."""

    def append(self, entry):
        super().append(entry)
        extra = f" REJECTED: {entry['problem']}" if entry["problem"] else ""
        if entry["replayed_thinking"] is not None:
            extra += f" (tool turns sent back with thinking: {entry['replayed_thinking']})"
        print(f"  [mock] call {len(self)}: {entry['role']} -> {entry['status']}{extra}", flush=True)


mock_claude.LOG = PrintingLog()
# GET /calls tells the step service how many calls the mock has answered, so a run whose Claude node is still
# on the mock credential is labelled as a mock run and written to output/mock/, apart from real runs.
mock_claude.Handler.do_GET = lambda self: self._send(
    200, {"calls": len(mock_claude.LOG), "chars": sum(e["chars"] for e in mock_claude.LOG)})

if __name__ == "__main__":
    print(f"Mock Claude API on {mock_claude.serve(PORT)} (free, answers from the answer key; Ctrl+C stops it)", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
