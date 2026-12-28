"""The no-model half of the sweep as a small local web service, for the n8n version (06).

n8n draws the sweep as a workflow of nodes. The steps that never need a model (load state, crawl, filter,
queue, route, reports) run here, through the same common/ code as the other versions, so the gates,
regexes, answer key and report layout stay identical. n8n calls this service with HTTP Request nodes; the
model steps (inbox read, rechecks, one gate check per posting, synthesis) are n8n's own AI nodes.

Only this computer can reach it: it listens on 127.0.0.1. start-n8n.ps1 starts it; by hand, from the
project folder:

    python 06_n8n\\step_server.py

Endpoints (JSON in, JSON out). n8n only ever sends the run id and the model's raw replies; the service
keeps each run's data in memory, so the canvas shows what each step decided, not the whole crawl.

  POST /front    steps 1 to 4 and the cost estimate          {live, model, test, auto_approve}
  GET  /tools/is_still_posted?run_id=&query=                 step 7's first tool
  GET  /tools/search_inbox?run_id=&query=                    step 7's second tool
  POST /queue    step 8, after the inbox read and rechecks    {run_id, inbox_text, recheck_text}
  POST /route    step 10, after one gate check per posting    {run_id, results: [{job_id, text}]}
  POST /report   steps 12 and 13                              {run_id, approved, recs_text}
"""
import json
import os
import sys
import threading
import traceback
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common import config, pipeline, prompts, report, sources  # noqa: E402
from common.schemas import GateReport, InboxDigest, Rechecks, Recommendations  # noqa: E402
from common.tools import make_recheck_tools, parse_json  # noqa: E402

FRAMEWORK = "n8n"
PORT = int(os.getenv("JOBSEARCH_STEPS_PORT", "8765"))
MOCK_PORT = int(os.getenv("JOBSEARCH_MOCK_PORT", "8792"))
LOCAL_MODEL = os.getenv("JOBSEARCH_LOCAL_MODEL", "qwen/qwen3.8-27b")
RUNS: dict[str, dict] = {}
LATEST: list[str] = []   # the newest run id, for tool calls that arrive without one
LOCK = threading.Lock()  # one request at a time: out_dir() reads a module-level folder setting


# ---------------------------------------------------------------- helpers
def model_for(choice: str) -> tuple[str, str]:
    """The model id the n8n model node should use, and the label the report prints."""
    if choice == "qwen":
        return LOCAL_MODEL, f"{LOCAL_MODEL} (local, LM Studio)"
    if choice == "mock":
        return config.MODEL, f"{config.MODEL} (mock answers, free test)"
    return config.MODEL, config.MODEL


def use_output(run: dict) -> None:
    """Mock runs write to output/mock/, apart from real runs, like tests/test_all.py."""
    sources.OUTPUT = ROOT / "output" / "mock" if run["test"] else config.OUTPUT


def mock_calls() -> int | None:
    """How many calls the free mock (mock_server.py) has answered so far; None when it is not running."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{MOCK_PORT}/calls", timeout=2) as r:
            return int(json.loads(r.read())["calls"])
    except Exception:  # noqa: BLE001
        return None


def rel(path) -> str:
    """Report paths relative to the project, with forward slashes: n8n's form pages read a backslash
    followed by n (as in output\\fixtures\\n8n) as a line break."""
    return Path(path).resolve().relative_to(ROOT).as_posix()


def get_run(run_id: str | None) -> dict:
    rid = run_id or (LATEST[-1] if LATEST else "")
    if rid not in RUNS:
        raise KeyError(f"unknown run_id {rid!r}: start a sweep first (POST /front)")
    return RUNS[rid]


def echo(run: dict) -> dict:
    """Fields every reply carries, so any n8n node can read them from $json without looking back."""
    return {"run_id": run["id"], "model_choice": run["choice"], "model_id": run["model_id"],
            "live": run["front"]["live"], "test": run["test"], "auto_approve": run["auto_approve"]}


def counts_line(front: dict) -> str:
    b = front["buckets"]
    return (f"cut date {front['cut']}; {len(front['crawl']['rows'])} board rows; {len(front['off_title'])} off-title; "
            f"{len(front['seen_rows'])} seen before; {len(front['older'])} older than the cut; buckets fed {len(b['fed'])}, "
            f"wrong {len(b['wrong'])}, far {len(b['far'])}, keep {len(b['keep'])}; {len(front['inbox'])} mails; "
            f"{len(front['indeed'])} Indeed cards")


def estimate_text(est: dict, choice: str, label: str) -> str:
    if choice == "mock":
        return "Test run with fictional data. The local mock reader answers all model calls. No paid API is needed."
    if choice == "qwen":
        return (f"{est['calls']} model calls on {label}. Free: the model runs on this computer "
                f"(about {est['tokens_in']:,} tokens in and {est['tokens_out']:,} out).")
    return (f"{est['calls']} model calls on {label}, about {est['tokens_in']:,} tokens in and {est['tokens_out']:,} out: "
            f"about ${est['dollars']}" + ("" if est["known_price"] else " (unknown model, priced at Opus rates)")
            + ". Nothing is spent until you approve. With the mock credential on the Claude node, it costs nothing.")


# ---------------------------------------------------------------- the steps
def front(body: dict) -> dict:
    """Steps 1 to 4, no model: last sweep's state, crawl, title filter, diff by job id, buckets, inbox, Indeed.
    Also the cost estimate (step 5 asks you in n8n) and the two prompts the parallel model steps need."""
    # The webhook cannot choose a real reader or read live data, even with an older export.
    automatic = body.get("auto_approve", False)
    test = body.get("test", False)
    if automatic is not False or test is not False or body.get("model") == "mock":
        if not (automatic is True and test is True and body.get("live") is False and body.get("model") == "mock"):
            raise ValueError("Automatic runs require the mock reader and fictional data. Import the current workflow or use the form.")
        choice = "mock"
    else:
        choice = "qwen" if str(body.get("model", "")).lower().startswith(("qwen", "local")) else "claude"
    model_id, label = model_for(choice)
    run = {"id": uuid.uuid4().hex[:12], "choice": choice, "model_id": model_id, "label": label,
           "test": test, "auto_approve": automatic, "mock_before": mock_calls()}
    use_output(run)
    run["front"] = pipeline.front_half(bool(body.get("live")), FRAMEWORK)
    run["estimate"] = pipeline.estimate_for(run["front"], model_id)
    if choice in ("mock", "qwen"):
        run["estimate"] |= {"dollars": 0.0, "known_price": True}
    RUNS[run["id"]] = run
    LATEST.append(run["id"])
    f = run["front"]
    return {**echo(run), "cut": f["cut"], "summary": counts_line(f), "estimate": run["estimate"],
            "estimate_text": estimate_text(run["estimate"], choice, label),
            "inbox_system": prompts.INBOX_SYSTEM,
            "inbox_prompt": prompts.render_mails(f["inbox"]) + "\n\n" + prompts.schema_instructions(InboxDigest),
            "recheck_system": prompts.RECHECK_SYSTEM,
            "recheck_prompt": prompts.render_rechecks(f["last"].get("rechecks", [])) + "\n\n"
            + prompts.schema_instructions(Rechecks)}


def tool(name: str, query: dict) -> str:
    """Step 7's tools: the same functions every framework wraps (common/tools.py)."""
    run = get_run((query.get("run_id") or [""])[0])
    is_still_posted, search_inbox = make_recheck_tools(pipeline.all_rows(run["front"]), run["front"]["inbox"])
    q = (query.get("query") or [""])[0]
    return is_still_posted(q) if name == "is_still_posted" else search_inbox(q)


def queue(body: dict) -> dict:
    """Step 8, no model: read the alert ids the inbox step found, then merge, dedupe and precheck. Returns one
    item per posting for step 9, each with the prompt its gate check reads."""
    run = get_run(body.get("run_id"))
    run["inbox"] = parse_json(body.get("inbox_text", ""), InboxDigest).model_dump()
    run["rechecks"] = [r.model_dump() for r in parse_json(body.get("recheck_text", ""), Rechecks).results]
    alert_ids = [i for m in run["inbox"]["items"] for i in m["alert_job_ids"]]
    run["queue"] = pipeline.build_queue(run["front"], alert_ids)
    q = run["queue"]
    tail = "\n\n" + prompts.schema_instructions(GateReport)
    return {**echo(run), "triage_system": prompts.TRIAGE_SYSTEM,
            "summary": f"{len(q['to_read'])} postings to read; {len(q['dupes'])} duplicates; "
                       f"{len(q['knocked_out'])} knocked out by the precheck; {len(run['rechecks'])} rechecks resolved",
            "postings": [{"job_id": p["id"], "employer": p["employer"], "title": p["title"],
                          "prompt": prompts.render_posting(p) + tail} for p in q["to_read"]]}


def route(body: dict) -> dict:
    """Step 10, no model: validate each gate report, then the routing rules decide. A reply that does not
    parse becomes 'unread' in the report instead of vanishing."""
    run = get_run(body.get("run_id"))
    reports, failed = [], []
    for r in body.get("results", []):
        try:
            reports.append({**parse_json(r.get("text", ""), GateReport).model_dump(), "job_id": r["job_id"]})
        except Exception as e:  # noqa: BLE001
            failed.append(f"{r.get('job_id')}: {str(e)[:120]}")
    run["routed"] = report.route_all(run["queue"]["to_read"], reports)
    run["pipeline_now"], run["changes"] = pipeline.update_pipeline(run["front"]["last"].get("pipeline", []),
                                                                   run["inbox"]["items"])
    text = prompts.render_synthesis_input(run["routed"], run["changes"], run["rechecks"], run["front"]["cut"])
    routes = [r["route"] for r in run["routed"]]
    return {**echo(run), "synth_system": prompts.SYNTH_SYSTEM,
            "synth_prompt": text + "\n\n" + prompts.schema_instructions(Recommendations),
            "summary": f"main {routes.count('main')}, bridge {routes.count('bridge')}, discard {routes.count('discard')}, "
                       f"unread {routes.count('unread')}",
            "routes": [{"job_id": r["job_id"], "employer": r["employer"], "route": r["route"],
                        "reason": r["route_reason"]} for r in run["routed"]],
            "parse_failures": failed}


def write(body: dict) -> dict:
    """Steps 12 and 13, no model: both reports, rotation, state for the next sweep. Declined runs get the
    no-model reports, as in every other version."""
    run = get_run(body.get("run_id"))
    approved = bool(body.get("approved"))
    now, before = mock_calls(), run["mock_before"]
    if approved and run["choice"] == "claude" and now is not None and before is not None and now > before:
        run["test"] = True   # the mock answered: the Claude node is still on the Mock Claude credential
        run["label"] = f"{run['model_id']} (mock answers: the Claude node uses the Mock Claude credential)"
    use_output(run)
    recs = parse_json(body["recs_text"], Recommendations).model_dump() if approved and body.get("recs_text") else None
    sweep = report.assemble(FRAMEWORK, run["label"], run["front"], run["estimate"], approved, run.get("queue"),
                            run.get("routed"), run.get("pipeline_now"), run.get("changes"), run.get("rechecks"), recs)
    paths = report.finish(sweep)
    by_id = {r["job_id"]: r for r in run.get("routed", [])}
    act = [f"{by_id[p['job_id']]['employer']}, {by_id[p['job_id']]['title']}: {p['next_step']}"
           for p in (recs or {}).get("act_now", []) if p["job_id"] in by_id]
    return {**echo(run), "approved": approved, "model": run["label"], "headline": (recs or {}).get("headline", ""),
            "act_now": act, "main_report": rel(paths[0]), "bridge_report": rel(paths[1])}


# ---------------------------------------------------------------- the web service
POSTS = {"/front": front, "/queue": queue, "/route": route, "/report": write}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"  [steps] {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}", flush=True)

    def _send(self, code: int, obj) -> None:
        raw = (obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "text/plain; charset=utf-8" if isinstance(obj, str) else "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _run(self, fn, *args) -> None:
        try:
            with LOCK:
                out = fn(*args)
            self._send(200, out)
        except KeyError as e:
            self._send(404, {"error": str(e)})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001 - n8n shows this message on the failed node
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            return self._send(200, {"ok": True, "framework": FRAMEWORK, "runs": len(RUNS)})
        name = url.path.removeprefix("/tools/")
        if name in ("is_still_posted", "search_inbox"):
            return self._run(tool, name, parse_qs(url.query))
        self._send(404, {"error": f"no such endpoint: {url.path}"})

    def do_POST(self):
        fn = POSTS.get(urlparse(self.path).path)
        if not fn:
            return self._send(404, {"error": f"no such endpoint: {self.path}"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        except json.JSONDecodeError as e:
            return self._send(400, {"error": f"body is not JSON: {e}"})
        self._run(fn, body)


class Server(ThreadingHTTPServer):
    # Python's default lets a second copy share the port on Windows, and requests then land on either copy.
    # Without it, a second start fails with "address already in use" instead.
    allow_reuse_address = False


def main() -> None:
    server = Server(("127.0.0.1", PORT), Handler)
    print(f"Sweep steps for n8n on http://127.0.0.1:{PORT} (Ctrl+C stops it)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
