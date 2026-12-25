"""Step 0: the half of the sweep that needs no model, in plain Python.

Run this first. It costs nothing, needs no API key and no framework, and shows exactly what the
AI versions receive before their first model call. The reports it writes are the ones you get
when the cost gate is declined.

    python 00_no_model/sweep_no_model.py
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import cli, config, pipeline, report  # noqa: E402

FRAMEWORK = "no-model"


def main():
    args = cli.parse(FRAMEWORK, model=False)
    front = pipeline.front_half(args.live, FRAMEWORK)                 # steps 1 to 4
    # Without a model, alert cards are found by pattern instead of by reading the mail.
    alert_ids = re.findall(r"li:\d+", " ".join(m["body"] for m in front["inbox"]))
    queue = pipeline.build_queue(front, alert_ids)                     # step 8
    est = pipeline.estimate_cost(config.MODEL, queue["to_read"], len(front["inbox"]))

    print(f"cut date {front['cut']} | board rows {len(front['crawl']['rows'])} | "
          f"off-title {len(front['off_title'])} | seen {len(front['seen_rows'])} | older {len(front['older'])}")
    for name, rows in queue["buckets"].items():
        print(f"  {name:5s} {len(rows):2d}  " + "; ".join(f"{r['employer']} ({r['title']})" for r in rows))
    print(f"duplicates {len(queue['dupes'])}, precheck knockouts {len(queue['knocked_out'])}")
    print(f"\nQUEUED FOR THE MODEL ({len(queue['to_read'])}):")
    for r in queue["to_read"]:
        print(f"  {r['id']:24s} {r['employer']} | {r['title']}" + ("  [card only]" if r["card_only"] else ""))
    print(cli.show_estimate(est, "any framework"))

    sweep = {"framework": FRAMEWORK, "model": "(none)", "date": report.today(), "front": front, "queue": queue,
             "routed": [], "pipeline": front["last"].get("pipeline", []), "pipeline_changes": [],
             "rechecks": [], "recs": None, "estimate": est, "approved": False}
    for p in report.finish(sweep):                                     # steps 12 and 13
        print("wrote", p)


if __name__ == "__main__":
    main()
