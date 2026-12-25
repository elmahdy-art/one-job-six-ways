"""Where a sweep reads from.

Fixture mode (the default) reads common/fixtures/: fictional employers built so that every gate, every
bucket and every inbox trap shows up once. Live mode calls the public job-board APIs of
Greenhouse, Lever, Ashby and Workable. Inbox and Indeed have no public API, so in
live mode they come from my_data/inbox.json and my_data/indeed.json if you create them (same format as the
fixtures), and are empty otherwise.
"""
import datetime
import html
import json
import re
import urllib.request
from pathlib import Path

from .config import FIXTURES, OUTPUT, ROOT

UA = {"User-Agent": "one-job-six-ways/1.0"}

# The company names in the boards' own web addresses. Add the employers you follow.
BOARDS = {
    "greenhouse": ["figma", "mozilla"],
    "lever": ["spotify"],
    "ashby": ["notion"],
    "workable": ["huggingface"],
}


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _get(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _text(markup: str) -> str:
    """HTML to plain text. Greenhouse escapes its HTML once more, hence the double unescape."""
    s = html.unescape(html.unescape(markup or ""))
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def _row(**kw) -> dict:
    row = {"id": "", "source": "", "board": "", "employer": "", "title": "", "location": "", "posted": "",
           "url": "", "pay": "", "employment_type": "", "applicants": None, "text": "", "card_only": False}
    row.update(kw)
    return row


# ---------------------------------------------------------------- live boards
def _greenhouse(board):
    d = _get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
    return [_row(id=f"gh:{board}:{j['id']}", source="greenhouse", board=board, employer=board,
                 title=j.get("title", ""), location=(j.get("location") or {}).get("name", ""),
                 posted=(j.get("first_published") or j.get("updated_at") or "")[:10],
                 url=j.get("absolute_url", ""), text=_text(j.get("content", "")))
            for j in d.get("jobs", [])]


def _lever(board):
    out = []
    for j in _get(f"https://api.lever.co/v0/postings/{board}?mode=json"):
        cat = j.get("categories") or {}
        sal = j.get("salaryRange") or {}
        pay = f"${sal['min']:,} to ${sal['max']:,} per {sal.get('interval', 'year')}" if sal.get("min") else ""
        lists = "\n".join(f"{x.get('text', '')}\n{_text(x.get('content', ''))}" for x in j.get("lists", []))
        posted = datetime.datetime.fromtimestamp(j.get("createdAt", 0) / 1000, datetime.timezone.utc)
        out.append(_row(id=f"lv:{board}:{j['id']}", source="lever", board=board, employer=board,
                        title=j.get("text", ""), location=f"{cat.get('location', '')} {j.get('workplaceType', '')}".strip(),
                        posted=posted.date().isoformat(), url=j.get("hostedUrl", ""), pay=pay,
                        employment_type=cat.get("commitment", ""),
                        text="\n".join([j.get("descriptionPlain", ""), lists, j.get("additionalPlain", "")])))
    return out


def _ashby(board):
    d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true")
    return [_row(id=f"ab:{board}:{j['id']}", source="ashby", board=board, employer=board,
                 title=j.get("title", ""), location=j.get("location", "") + (" (remote)" if j.get("isRemote") else ""),
                 posted=(j.get("publishedAt") or "")[:10], url=j.get("jobUrl", ""),
                 pay=((j.get("compensation") or {}).get("compensationTierSummary") or ""),
                 employment_type=j.get("employmentType", ""), text=j.get("descriptionPlain", ""))
            for j in d.get("jobs", [])]


def _workable(board):
    d = _get(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true")
    return [_row(id=f"wk:{board}:{j.get('shortcode', '')}", source="workable", board=board, employer=board,
                 title=j.get("title", ""),
                 location=", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)
                 + (" (remote)" if j.get("telecommuting") else ""),
                 posted=(j.get("published_on") or "")[:10], url=j.get("url", ""),
                 employment_type=j.get("employment_type", ""), text=_text(j.get("description", "")))
            for j in d.get("jobs", [])]


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "workable": _workable}


def crawl_boards(live: bool) -> dict:
    """Step 2, CRAWL. Returns every row from every board, plus which boards answered."""
    if not live:
        return _load(FIXTURES / "boards.json", {})
    rows, boards_live, boards_dead = [], [], []
    for kind, slugs in BOARDS.items():
        for slug in slugs:
            try:
                got = FETCHERS[kind](slug)
                rows += got
                boards_live.append(f"{kind}:{slug}({len(got)})")
            except Exception as e:  # dead boards are normal: slugs move, companies switch ATS
                boards_dead.append(f"{kind}:{slug} ({str(e)[:30]})")
    return {"rows": rows, "boards_live": boards_live, "boards_dead": boards_dead}


# ---------------------------------------------------------------- the other sources
def read_inbox(live: bool) -> list[dict]:
    """Mail since the last sweep: job-alert digests, employer replies, recruiter mail."""
    return _load(ROOT / "my_data" / "inbox.json", []) if live else _load(FIXTURES / "inbox.json", [])


def read_indeed(live: bool) -> list[dict]:
    """Indeed search cards: the fixture ones, or in live mode the ones you paste into my_data/indeed.json.
    Only the card text is judged, and the report says so."""
    cards = _load(ROOT / "my_data" / "indeed.json", []) if live else _load(FIXTURES / "indeed.json", [])
    return [_row(**c, source="indeed", card_only=True) for c in cards]


def alert_postings() -> dict:
    """Full text behind the job-alert cards."""
    return {p["id"]: _row(**p, source="alert") for p in _load(FIXTURES / "alert_postings.json", [])}


def out_dir(live: bool, framework: str) -> Path:
    """Each framework writes to its own folder, so the runs can be compared side by side."""
    return OUTPUT / ("live" if live else "fixtures") / framework


def load_last_sweep(live: bool, framework: str) -> dict:
    """Step 1, LOAD STATE: the last sweep's date (the cut), the job ids already seen, the carried
    rechecks, and the pipeline of applications already sent. Fixture runs always start from the same
    fictional state, so every run (and every framework) sees the same sweep."""
    if not live:
        return _load(FIXTURES / "last_sweep.json", {})
    week_ago = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    return _load(out_dir(live, framework) / "state" / "last_sweep.json",
                 {"date": week_ago, "seen_ids": [], "rechecks": [], "pipeline": []})


def save_sweep_state(live: bool, framework: str, state: dict) -> Path:
    path = out_dir(live, framework) / "state" / "last_sweep.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    return path
