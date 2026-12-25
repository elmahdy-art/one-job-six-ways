"""The steps of a sweep that never need a model. Every framework version calls these same functions,
so the only thing that changes between versions is how the model steps are orchestrated.

The regexes only catch the obvious cases. Anything they let through is read by the model in step 9.
"""
import re

from .config import SALARY_FLOOR

TITLE = re.compile(r"\b(designer|design|art director|creative director|creative lead|typograph|"
                   r"layout|publication|editorial|brand|visual|graphic|presentation|production artist|"
                   r"prepress|desktop publish|infographic|multimedia|illustrat|print)\b", re.I)
NOT = re.compile(r"\b(engineer|software|developer|scientist|sales|account executive|recruit|"
                 r"legal|counsel|nurse|physician|driver|warehouse|security engineer|data engineer|"
                 r"product manager|program manager|intern\b|internship|instructional design)\b", re.I)
FED = re.compile(r"federal\b|clearance|ts/sci|cleared|defen[cs]e contractor", re.I)  # add employers to skip here
WRONG = re.compile(r"\bux\b|ui/ux|ux/ui|product designer|motion|video|animator|3d|interior|industrial|"
                   r"fashion|apparel|textile|web designer|landscape|architect|game|sound|jewelry|footwear|"
                   r"instructional|intern\b|internship|director|vp\b|head of", re.I)
NEAR = re.compile(r"remote|united states|anywhere|arlington|washington|\bdc\b|d\.c\.|"
                  r"alexandria|us-remote|usa", re.I)
# A card can say New York while the posting's benefits list says "Fully remote". The text wins,
# so 'far' also looks in the posting text when there is one.
REMOTE_TEXT = re.compile(r"fully remote|100% remote|remote (?:within|in|across|anywhere in) the (?:u\.?s\.?|united states)",
                         re.I)
CLEARANCE = re.compile(r"security clearance|secret clearance|top secret|ts/sci|public trust|"
                       r"(?:active|current) (?:secret|clearance)|ability to obtain (?:and maintain )?a\w* \w*\s?clearance",
                       re.I)


def job_key(row: dict) -> str:
    return row["id"]


def company_title_key(row: dict) -> tuple:
    """The same seat under two ids (an Indeed card of an ATS posting, or a repost) shares this key."""
    return (re.sub(r"\W+", "", row["employer"].lower()), re.sub(r"\W+", "", row["title"].lower()))


# ---------------------------------------------------------------- step 3: filter, diff, bucket
def title_filter(rows: list[dict]) -> tuple[list, list]:
    kept = [r for r in rows if TITLE.search(r["title"]) and not NOT.search(r["title"])]
    dropped = [r for r in rows if r not in kept]
    return kept, dropped


def diff_seen(rows: list[dict], seen_ids: set) -> tuple[list, list]:
    """New rows by JOB ID, never by URL (job sites change their URLs, which would
    make old rows look new)."""
    new = [r for r in rows if job_key(r) not in seen_ids]
    return new, [r for r in rows if job_key(r) in seen_ids]


def since_cut(rows: list[dict], cut: str) -> tuple[list, list]:
    """Undated rows count as fresh."""
    fresh = [r for r in rows if not r["posted"] or r["posted"] >= cut]
    return fresh, [r for r in rows if r not in fresh]


def bucket(rows: list[dict]) -> dict:
    """fed / wrong / far / keep, by title and location only. Only 'keep' is read in full."""
    out = {"fed": [], "wrong": [], "far": [], "keep": []}
    for r in rows:
        if FED.search(f"{r['title']} {r['employer']} {r['location']}"):
            out["fed"].append(r)
        elif WRONG.search(r["title"]):
            out["wrong"].append(r)
        elif not NEAR.search(f"{r['location']} {r['employment_type']}") and not REMOTE_TEXT.search(r["text"]):
            out["far"].append(r)
        else:
            out["keep"].append(r)
    return out


def merge_sources(keep: list[dict], alert_cards: list[dict], indeed: list[dict], seen_ids: set) -> tuple[list, list]:
    """One queue for the model: board rows first (full text), then alert postings, then Indeed cards.
    A seat already in the queue under another id is dropped as a duplicate."""
    queue, dupes, seen_ct = [], [], set()
    for r in keep + alert_cards + indeed:
        if job_key(r) in seen_ids:
            continue
        k = company_title_key(r)
        if k in seen_ct:
            dupes.append(r)
            continue
        seen_ct.add(k)
        queue.append(r)
    return queue, dupes


def precheck(row: dict) -> str | None:
    """A hard knockout written in the text needs no model: return the reason, or None."""
    m = CLEARANCE.search(row["text"])
    return f'clearance line: "{m.group(0)}"' if m else None


# ---------------------------------------------------------------- step 10: route (code decides)
HARD_GATES = ("craft", "travel", "clearance", "location")


def meets_floor(report: dict) -> bool | None:
    """None when no pay is posted. A range passes when its top reaches the floor: with an $80,000
    floor, $70,000 to $85,000 passes and $60,000 to $70,000 does not."""
    if report.get("pay_period") != "year" or not report.get("pay_max"):
        return None
    return report["pay_max"] >= SALARY_FLOOR


def route(report: dict) -> tuple[str, str]:
    """The model judged each gate; this function applies the routing rules. Same input, same route,
    every time, whatever framework produced the report.

    main    : every gate passes (salaried full time, floor met or pay not posted)
    bridge  : the hard gates pass, but it is hourly, part time, contract, freelance or under the floor
    discard : a hard gate fails (craft, travel, clearance, location)
    """
    for gate in HARD_GATES:
        if report[gate]["result"] == "fail":
            return "discard", f"{gate}: {report[gate]['evidence']}"
    floor = meets_floor(report)
    if report["employment"]["result"] == "fail":
        return "bridge", f"employment: {report['employment']['evidence']}"
    if report.get("pay_period") == "hour":
        return "bridge", "hourly pay"
    if floor is False:
        return "bridge", f"under the ${SALARY_FLOOR:,} floor (posted top ${report['pay_max']:,.0f})"
    return "main", "all gates pass" + ("" if floor else " (pay not posted)")


def unclear_gates(report: dict) -> list[str]:
    return [g for g in HARD_GATES + ("employment",) if report[g]["result"] == "unclear"]


# ---------------------------------------------------------------- step 10 too: pipeline from the inbox
def update_pipeline(pipeline: list[dict], mail_items: list[dict]) -> tuple[list[dict], list[str]]:
    """Move each application's status from the classified mail. Returns the new pipeline and one line
    per change. A mail that matches no application is reported, never silently dropped."""
    status_for = {"confirmation": "applied, receipt in inbox", "rejection": "rejected",
                  "interview": "INTERVIEW STAGE"}
    changes, new = [], [dict(p) for p in pipeline]
    for m in mail_items:
        if m["kind"] not in status_for:
            continue
        hit = next((p for p in new if p["employer"].lower() in m["employer"].lower()
                    or m["employer"].lower() in p["employer"].lower()), None)
        if hit:
            hit["status"] = status_for[m["kind"]]
            hit["last_mail"] = m["date"]
            changes.append(f"{hit['employer']}, {hit['role']}: {hit['status']} ({m['date']}: {m['summary']})")
        else:
            changes.append(f"UNMATCHED {m['kind']} mail from {m['employer']}: {m['summary']}")
    return new, changes


# ---------------------------------------------------------------- the cost gate
PRICES = {  # dollars per million tokens (input, output); Anthropic list prices, Sept 2026
    "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-4-5": (1.0, 5.0),
}


def estimate_cost(model: str, postings: list[dict], mails: int, overhead: float = 1.0) -> dict:
    """Rough cost of the model steps, shown to you BEFORE they run. About 4 characters per token; 1,500 output tokens per call,
    thinking included. 'overhead' covers the extra turns agent frameworks add."""
    calls = len(postings) + 3  # one per posting, plus inbox, rechecks, synthesis
    tokens_in = sum(2_000 + len(p["text"]) // 4 for p in postings) + 1_500 * max(mails, 1) + 2 * 8_000
    tokens_out = 1_500 * calls
    tokens_in, tokens_out = int(tokens_in * overhead), int(tokens_out * overhead)
    price_in, price_out = PRICES.get(model, (4.0, 20.0))
    dollars = tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out
    return {"calls": calls, "tokens_in": tokens_in, "tokens_out": tokens_out, "dollars": round(dollars, 2),
            "known_price": model in PRICES}


def estimate_for(front: dict, model: str, overhead: float = 1.0) -> dict:
    """The estimate shown before ANY model call. The exact queue depends on the inbox read (alert cards),
    so this counts every candidate that could reach the model: an upper bound, never an undercount."""
    candidates = front["buckets"]["keep"] + list(front["alert_postings"].values()) + front["indeed"]
    return estimate_cost(model, candidates, len(front["inbox"]), overhead)


# ---------------------------------------------------------------- the whole no-model front half
def front_half(live: bool, framework: str) -> dict:
    """Steps 1 to 4 in one call: load state, crawl, filter, diff, bucket, and read the inbox and Indeed.
    Returns everything the model steps and the reports need."""
    from . import sources

    last = sources.load_last_sweep(live, framework)
    cut, seen = last.get("date", ""), set(last.get("seen_ids", []))
    crawl = sources.crawl_boards(live)
    titled, off_title = title_filter(crawl["rows"])
    new, seen_rows = diff_seen(titled, seen)
    fresh, older = since_cut(new, cut)
    # Postings the last sweep queued but got no usable report for are read now, whatever their date.
    carry = set(last.get("carry_ids", []))
    fresh += [r for r in older if r["id"] in carry]
    older = [r for r in older if r["id"] not in carry]
    buckets = bucket(fresh)
    return {
        "live": live, "framework": framework, "cut": cut, "last": last, "crawl": crawl, "off_title": off_title,
        "seen_rows": seen_rows, "older": older, "buckets": buckets,
        "inbox": sources.read_inbox(live), "indeed": sources.read_indeed(live),
        "alert_postings": sources.alert_postings() if not live else {},
    }


def build_queue(front: dict, alert_ids: list[str]) -> dict:
    """Step 8: merge board rows with the postings behind the alert cards and the Indeed cards, run the
    cheap filters on the newcomers too, and precheck. Needs the alert ids the inbox step extracted."""
    seen = set(front["last"].get("seen_ids", []))
    alerts = [front["alert_postings"][i] for i in alert_ids if i in front["alert_postings"]]
    extra = bucket(alerts + front["indeed"])
    # A new dict, never front["buckets"] changed in place: LangGraph rebuilds state from its checkpoints,
    # so an in-place change to an input would be lost when the state is read back later.
    buckets = {name: front["buckets"][name] + (extra[name] if name != "keep" else []) for name in front["buckets"]}
    queue, dupes = merge_sources(front["buckets"]["keep"], [r for r in alerts if r in extra["keep"]],
                                 [r for r in front["indeed"] if r in extra["keep"]], seen)
    to_read, knocked_out = [], []
    for r in queue:
        reason = precheck(r)
        (knocked_out.append({**r, "reason": reason}) if reason else to_read.append(r))
    return {"to_read": to_read, "knocked_out": knocked_out, "dupes": dupes, "buckets": buckets}


def all_rows(front: dict) -> list[dict]:
    """Every row this sweep saw, any bucket, any date: what a 'still posted?' recheck searches."""
    alerts = list(front["alert_postings"].values())
    return front["crawl"]["rows"] + front["indeed"] + alerts
