"""A fake Claude API for free plumbing tests. It is not a model: it answers from the fixtures' answer
key, so it tests the wiring of each framework (requests, tools, parsing, routing, reports), never
the quality of the judgement.

It behaves like Claude Opus 5.5 where frameworks tend to break:
- rejects temperature, top_p and top_k (400), forced tool choice ("any" or "tool", 400) and disabled thinking.
  It is stricter than API version 2023-06-01 here, which still accepts temperature 1. Version 2026-10-21 does not
- starts every reply with a thinking block, as Opus 5.5 does
- logs, per request, whether earlier tool-use turns were sent back with their thinking blocks

Used by tests/test_all.py. Not needed for real runs.
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG: list[dict] = []
DUMPS: list[dict] = []   # gate requests whose job id the mock could not find


def gate(result, evidence):
    return {"result": result, "evidence": evidence}


P = gate("pass", "stated in the posting")
GATES = {  # the answer key in README.md, as GateReports
    "gh:harborpolicy:5112": dict(craft=P, travel=P, clearance=P, location=P, employment=P, pay=(82000, 96000, "year")),
    "ab:ledgerline:9f2c": dict(craft=P, travel=P, clearance=P, location=gate("pass", "fully remote within the United States"),
                               employment=P, pay=(140000, 160000, "year")),
    "li:4470001001": dict(craft=P, travel=P, clearance=P, location=P, employment=P, pay=(80000, 95000, "year")),
    "lv:northgate:c7": dict(craft=P, travel=P, clearance=P, location=P, employment=gate("fail", "six months, $45 per hour"),
                            pay=(45, 45, "hour")),
    "in:7f31": dict(craft=P, travel=P, clearance=P, location=P, employment=gate("fail", "Part-time"), pay=(32, 40, "hour")),
    "lv:tidewater:t9": dict(craft=P, travel=P, clearance=gate("fail", "supports our U.S. Department of Labor client"),
                            location=P, employment=P, pay=(85000, 95000, "year")),
    "gh:meridian:3301": dict(craft=P, travel=gate("fail", "travel to client sites two weeks of every month"), clearance=P,
                             location=P, employment=P, pay=(85000, 105000, "year")),
    "wk:brightfield:B88": dict(craft=gate("fail", "lead photographer for campus events"), travel=P, clearance=P,
                               location=P, employment=P, pay=(78000, 84000, "year")),
    "in:8a02": dict(craft=gate("fail", "Teach Adobe basics"), travel=P, clearance=P, location=P,
                    employment=gate("fail", "Part-time"), pay=(20, 20, "hour")),
}
MAILS = {
    "mail-01": ("rejection", "Bluepeak Consulting", "Graphic Designer", "2026-09-29", "not selected for further consideration", []),
    "mail-02": ("interview", "Northfield Bank", "Senior Graphic Designer", "2026-09-30", "invite you to a 30-minute video interview", []),
    "mail-03": ("job_alert", "LinkedIn", "graphic designer alert", "2026-10-01", "3 new jobs",
                ["li:4470001001", "li:4470001002", "li:4470001003"]),
    "mail-04": ("other", "Indeed", "Print & Layout Specialist", "2026-10-01", "Complete your application (not sent)", []),
    "mail-05": ("confirmation", "Lakeshore Institute", "Senior Graphic Designer", "2026-10-02", "Application received", []),
}


# What the scripted model says about the jobs that pass: (the craft, why it fits, why now, next step).
WORDS = {
    "gh:harborpolicy:5112": ("Lays out research reports in InDesign, keeps the report templates and designs charts.",
                             "Long documents and templates are the core of the job.",
                             "41 applicants so far, and the work is long reports and templates.",
                             "Apply on the employer's site and lead with report layouts."),
    "ab:ledgerline:9f2c": ("Owns the brand guidelines and the presentation templates across print and web.",
                           "Brand systems and executive presentations.",
                           "212 applicants already. The card says New York, but the posting says fully remote.",
                           "Apply today and show a presentation template system."),
    "li:4470001001": ("Typesets books and journal issues and prepares print and accessible files.",
                      "Book and journal typesetting with accessible PDF work.",
                      "It only turned up in the job alert mail, with 38 applicants.",
                      "Send two book or journal samples."),
    "lv:northgate:c7": ("Adapts an annual report into print and digital sizes.", "Press ready files and a template library.",
                        "Six months at $45 an hour, remote.", "Ask the agency for the start date."),
    "in:7f31": ("Lays out leveled readers and teacher guides in InDesign.", "Long document layout, 25 to 30 hours a week.",
                "Still listed, and only the card could be read.", "Open the full posting before applying."),
}
NO_WORDS = ("See the posting.", "Does not pass every gate.", "", "")


def flat(content) -> str:
    """Text of a string or of a list of content blocks (text, tool_result), with real line breaks."""
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if b.get("type") == "text":
            out.append(b["text"])
        elif b.get("type") == "tool_result":
            out.append(flat(b.get("content", "")))
    return "\n".join(out)


def all_text(body: dict) -> str:
    """System prompt plus every text block, for spotting the role and the job id."""
    return "\n".join([flat(body.get("system", ""))] + [flat(m["content"]) for m in body["messages"]])


def role(body: dict) -> str:
    system = flat(body.get("system", ""))
    for key, name in (("You verify the sweep lead", "skeptic"), ("You are the sweep lead", "lead"),
                      ("You screen job postings", "gate"), ("You read the job-search inbox", "inbox"),
                      ("You resolve the items carried over", "recheck")):
        if key in system:
            return name
    return "unknown"


def has_tool_results(body: dict) -> bool:
    return any(isinstance(m["content"], list) and any(b.get("type") == "tool_result" for b in m["content"])
               for m in body["messages"] if m["role"] == "user")


def tool_named(body: dict, *words) -> dict | None:
    for t in body.get("tools", []):
        if all(w in t["name"].lower() for w in words):
            return t
    return None


def call(tool: dict, value: str, n: int) -> dict:
    prop = next(iter(tool["input_schema"].get("properties", {"query": {}})))
    return {"type": "tool_use", "id": f"toolu_mock_{n}", "name": tool["name"], "input": {prop: value}}


def answer(body: dict) -> tuple[list, str]:
    """Return (content blocks after the thinking block, stop_reason)."""
    r, text = role(body), all_text(body)
    if r == "gate":
        ids = re.findall(r"job_id: (\S+)", text)
        jid = ids[-1] if ids else "unknown"
        if jid not in GATES:  # keep the request for debugging: what did the framework actually send?
            DUMPS.append(body)
        g = GATES.get(jid, dict(craft=gate("unclear", "mock"), travel=P, clearance=gate("unclear", "mock"),
                                location=P, employment=P, pay=(None, None, "unknown")))
        lo, hi, per = g["pay"]
        out = {"job_id": jid, "employer": "(mock)", "title": "(mock)", "day_to_day_craft": WORDS.get(jid, NO_WORDS)[0],
               **{k: g[k] for k in ("craft", "travel", "clearance", "location", "employment")},
               "pay_min": lo, "pay_max": hi, "pay_period": per, "why_it_fits": WORDS.get(jid, NO_WORDS)[1], "red_flags": []}
        m = re.search(rf"job_id: {re.escape(jid)}\nsource: [^\n]*\nemployer: ([^\n]*)\ntitle: ([^\n]*)", text)
        if m:
            out["employer"], out["title"] = m.group(1), m.group(2)
        return [{"type": "text", "text": json.dumps(out)}], "end_turn"
    if r == "inbox":
        items = [{"mail_id": k, "kind": v[0], "employer": v[1], "role": v[2], "date": v[3], "summary": v[4],
                  "alert_job_ids": v[5]} for k, v in MAILS.items() if k in text]
        return [{"type": "text", "text": json.dumps({"items": items})}], "end_turn"
    if r == "recheck":
        posted, inbox = tool_named(body, "posted"), tool_named(body, "inbox")
        if posted and inbox and not has_tool_results(body):   # first turn: four tool calls at once
            return [call(posted, "Civic Ledger", 1), call(posted, "Sagebrush", 2), call(posted, "Pagewell", 3),
                    call(inbox, "Northfield", 4)], "tool_use"
        res = [{"item": "Civic Ledger Foundation, Graphic Designer", "status": "still open", "evidence": "FOUND gh:civicledger:4410"},
               {"item": "Sagebrush Council, Senior Designer", "status": "still open", "evidence": "FOUND gh:sagebrush:210 (older row)"},
               {"item": "Northfield Bank reply", "status": "answered", "evidence": "2026-09-30 interview invitation"},
               {"item": "Pagewell Learning on Indeed", "status": "still open", "evidence": "FOUND in:7f31"}]
        return [{"type": "text", "text": json.dumps({"results": res})}], "end_turn"
    if r == "lead":
        rows = re.findall(r'"job_id": "([^"]+)",\s*"route": "(main|bridge)"', text)
        pick = lambda jid: {"job_id": jid, "why_now": WORDS.get(jid, NO_WORDS)[2], "next_step": WORDS.get(jid, NO_WORDS)[3]}
        recs = {"headline": "Northfield Bank wants a video interview. Three salaried jobs are worth applying to first.",
                "act_now": [pick(j) for j, rt in rows if rt == "main"],
                "bridge_picks": [pick(j) for j, rt in rows if rt == "bridge"], "watch": ["Pagewell Learning: only the Indeed card was read."]}
        return [{"type": "text", "text": json.dumps(recs)}], "end_turn"
    if r == "skeptic":
        reader = tool_named(body, "posting")
        ids = re.findall(r'"job_id": "([^"]+)"', text)
        if reader and ids and not has_tool_results(body):
            return [call(reader, ids[0], 9)], "tool_use"
        return [{"type": "text", "text": "VERIFIED"}], "end_turn"
    return [{"type": "text", "text": "mock: unknown role"}], "end_turn"


def check(body: dict) -> str | None:
    """The Opus 5.5 rules a framework can trip over. Returns an error message, or None."""
    for p in ("temperature", "top_p", "top_k"):
        if p in body:
            return f"{p} is not supported for this model"
    tc = body.get("tool_choice") or {}
    if tc.get("type") in ("any", "tool"):
        return 'tool_choice: type "tool" and "any" are not supported for this model.'
    th = body.get("thinking") or {}
    if th.get("type") == "disabled" or "budget_tokens" in th:
        return "thinking cannot be disabled or budgeted on this model"
    if body.get("stream"):
        return "mock: streaming is not implemented"
    return None


def replayed_thinking(body: dict) -> bool | None:
    """True if every earlier assistant tool-use turn came back starting with its thinking block."""
    turns = [m for m in body["messages"] if m["role"] == "assistant" and isinstance(m["content"], list)
             and any(b.get("type") == "tool_use" for b in m["content"])]
    if not turns:
        return None
    return all(m["content"][0].get("type") == "thinking" for m in turns)


def prompt_chars(body: dict) -> int:
    """How much text the model is asked to read in this call: system prompt, messages and tool descriptions."""
    return sum(len(json.dumps(body[k], ensure_ascii=False)) for k in ("system", "messages", "tools") if body.get(k))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        problem = check(body)
        entry = {"role": role(body), "status": 400 if problem else 200, "problem": problem,
                 "replayed_thinking": replayed_thinking(body), "chars": prompt_chars(body), "ua": self.headers.get("user-agent", "")[:40]}
        LOG.append(entry)
        if problem:
            return self._send(400, {"type": "error", "error": {"type": "invalid_request_error", "message": problem}})
        blocks, stop = answer(body)
        content = [{"type": "thinking", "thinking": "", "signature": "mock-signature"}] + blocks
        self._send(200, {"id": f"msg_mock_{len(LOG)}", "type": "message", "role": "assistant", "model": body["model"],
                         "content": content, "stop_reason": stop, "stop_sequence": None,
                         "usage": {"input_tokens": len(json.dumps(body)) // 4, "output_tokens": 200}})

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def serve(port: int = 0) -> str:
    """Start the mock in a background thread and return its base URL. Port 0 lets the system pick a free
    port, so the mock never collides with another local server."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"
