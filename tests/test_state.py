"""Free test of what one sweep hands to the next (common/report.save_state and the carry in front_half).
No model, no network: it runs on the fixtures and writes only to a temporary folder.

    python tests\\test_state.py

The two rules it checks (breaking either one loses postings):
1. A declined cost gate changes nothing: same cut date, same seen ids, same carried rechecks next time.
2. A posting the model was asked to read but no usable report came back for is not marked seen; it is carried
   (carry_ids) and the next sweep reads it even when its posting date is older than the new cut date.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common import pipeline, report, sources  # noqa: E402

FW = "state-test"
problems: list[str] = []


def expect(ok: bool, what: str) -> None:
    print(("  ok    " if ok else "  FAIL  ") + what)
    if not ok:
        problems.append(what)


with tempfile.TemporaryDirectory() as tmp:
    sources.OUTPUT = Path(tmp)
    state_file = sources.out_dir(False, FW) / "state" / "last_sweep.json"
    front = pipeline.front_half(False, FW)
    last = front["last"]
    est = pipeline.estimate_for(front, "claude-opus-5-5")

    print("1. declined cost gate")
    declined = report.assemble(FW, "test", front, est, approved=False)
    expect(report.save_state(declined) is None, "save_state returns nothing")
    expect(not state_file.exists(), "no state file written, so the next sweep starts from the same point")

    print("2. approved run with one unread posting and no synthesis")
    queue = pipeline.build_queue(front, [])
    unread_id, read_id = queue["to_read"][0]["id"], queue["to_read"][1]["id"]
    routed = [{"job_id": unread_id, "route": "unread"}, {"job_id": read_id, "route": "main"}]
    approved = report.assemble(FW, "test", front, est, approved=True, queue=queue, routed=routed, recs=None)
    report.save_state(approved)
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    expect(unread_id not in saved["seen_ids"], f"unread {unread_id} is not marked seen")
    expect(saved["carry_ids"] == [unread_id], "it is carried in carry_ids")
    expect(read_id in saved["seen_ids"], f"read {read_id} is marked seen")
    expect(saved["rechecks"] == last["rechecks"], "carried rechecks survive when there is no synthesis")

    print("3. the next sweep reads a carried posting whatever its date")
    older = front["older"]
    expect(len(older) >= 1, "the fixtures have a posting older than the cut")
    if older:
        old_id = older[0]["id"]
        real_load = sources.load_last_sweep
        sources.load_last_sweep = lambda live, framework: {**last, "carry_ids": [old_id]}
        try:
            nxt = pipeline.front_half(False, FW)
        finally:
            sources.load_last_sweep = real_load
        in_buckets = any(r["id"] == old_id for rows in nxt["buckets"].values() for r in rows)
        expect(in_buckets, f"{old_id} reaches the buckets")
        expect(all(r["id"] != old_id for r in nxt["older"]), f"{old_id} is no longer dropped as older than the cut")

print("\nstate: " + ("PASS" if not problems else f"FAIL ({len(problems)})"))
sys.exit(1 if problems else 0)
