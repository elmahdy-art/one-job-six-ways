"""Marks a finished run against the answer key in the README. Made for runs on a real model, where the
answers are not scripted. It calls no model and changes nothing.

    python tests/score.py output/fixtures/langchain/results-2026-12-22.json

Every run on the invented data writes a results file next to its reports. Give more than one file to
compare runs.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "common" / "fixtures"

# job id: (list it belongs on, the gate that should fail for a discard, lowest pay, highest pay, period)
KEY = {
    "gh:harborpolicy:5112": ("main", None, 82000, 96000, "year"),
    "ab:ledgerline:9f2c": ("main", None, 140000, 160000, "year"),
    "li:4470001001": ("main", None, 80000, 95000, "year"),
    "lv:northgate:c7": ("bridge", None, 45, 45, "hour"),
    "in:7f31": ("bridge", None, 32, 40, "hour"),
    "lv:tidewater:t9": ("discard", "clearance", 85000, 95000, "year"),
    "gh:meridian:3301": ("discard", "travel", 85000, 105000, "year"),
    "wk:brightfield:B88": ("discard", "craft", 78000, 84000, "year"),
    "in:8a02": ("discard", "craft", 20, 20, "hour"),
}
GATES = ("craft", "travel", "clearance", "location", "employment")
MAIL = {"Northfield": "INTERVIEW", "Bluepeak": "REJECT", "Lakeshore": "CONFIRM|RECEI"}
RECHECKS = {"Civic Ledger": "still open", "Sagebrush": "still open", "Northfield": "answered", "Pagewell": "still open"}


def plain(s: str) -> str:
    """Lower case, one space, straight quotes: so a quote is compared by its words."""
    s = s.lower().replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", re.sub(r"[\u2010-\u2015]", "-", s)).strip(" .\"'")


def postings() -> dict:
    """Everything the model was shown for each posting, as one searchable text."""
    rows = json.loads((FIXTURES / "boards.json").read_text(encoding="utf-8"))["rows"]
    rows += json.loads((FIXTURES / "alert_postings.json").read_text(encoding="utf-8"))
    rows += json.loads((FIXTURES / "indeed.json").read_text(encoding="utf-8"))
    return {r["id"]: plain(" ".join(str(v) for v in r.values() if v)) for r in rows}


def quote_is_real(evidence: str, text: str) -> bool | None:
    """True or False for a quote, None when the model says the posting states nothing."""
    e = plain(evidence)
    if not e or "not stated" in e:
        return None
    parts = [p for p in re.split(r"\s*(?:\.\.\.|\u2026|;| / )\s*", e) if len(p) > 3] or [e]
    return all(p.strip(" .\"'") in text for p in parts)


def score(path: Path) -> dict:
    run = json.loads(path.read_text(encoding="utf-8"))
    jobs, text, misses = {j["job_id"]: j for j in run["routed"]}, postings(), []
    routes = reasons = pay = quotes = real = 0
    for jid, (route, gate, lo, hi, period) in KEY.items():
        j = jobs.get(jid)
        if not j or j["route"] not in ("main", "bridge", "discard"):
            misses.append(f"{jid}: not read")
            continue
        if j["route"] == route:
            routes += 1
        else:
            misses.append(f"{j['employer']}: went to {j['route']} ({j['route_reason'][:110]}), belongs on {route}")
        reasons += gate is not None and j[gate]["result"] == "fail"
        if (j.get("pay_min"), j.get("pay_max"), j.get("pay_period")) == (lo, hi, period):
            pay += 1
        else:
            misses.append(f"{j['employer']}: read the pay as {j.get('pay_min')} to {j.get('pay_max')} a {j.get('pay_period')}")
        for g in GATES:
            ok = quote_is_real(j[g]["evidence"], text[jid])
            if ok is not None:
                quotes += 1
                real += ok
                if not ok:
                    misses.append(f"{j['employer']}, {g}: \"{j[g]['evidence'][:110]}\" is not in the posting")
    changes = "\n".join(run["changes"]).upper()
    mail = 0
    for name, want in MAIL.items():
        hit = any(name.upper() in line and re.search(want, line) for line in changes.splitlines())
        mail += hit
        if not hit:
            misses.append(f"mail from {name}: not recorded as {want.split('|')[0].lower()}")
    false_receipt = "PRINT & LAYOUT" in changes and "CONFIRM" in changes
    if false_receipt:
        misses.append("the unfinished Indeed form was recorded as a sent application")
    checks = 0
    for name, want in RECHECKS.items():
        got = next((r["status"] for r in run["rechecks"] if name.lower() in r["item"].lower()), "missing")
        checks += got == want
        if got != want:
            misses.append(f"recheck {name}: {got}, should be {want}")
    return {"file": path.name, "model": run["model"], "postings": f"{routes}/{len(KEY)}", "right reason": f"{reasons}/{sum(1 for k in KEY.values() if k[1])}",
            "pay": f"{pay}/{len(KEY)}", "quotes found": f"{real}/{quotes}", "mail": f"{mail + (not false_receipt)}/{len(MAIL) + 1}",
            "rechecks": f"{checks}/{len(RECHECKS)}", "misses": misses}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for name in sys.argv[1:]:
        s = score(Path(name))
        print(f"\n{s['file']}, {s['model']}")
        for k in ("postings", "right reason", "pay", "quotes found", "mail", "rechecks"):
            print(f"  {k:13} {s[k]}")
        for m in s["misses"]:
            print("  -", m)
