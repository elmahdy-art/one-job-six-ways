"""Steps 10, 12 and 13: route the gate reports, write SWEEP-<date>.md and BRIDGE-SWEEP-<date>.md,
rotate older reports into sweeps/, save the state the next sweep starts from."""
import datetime
import json
import re
import shutil
from pathlib import Path

from . import pipeline, sources



def route_all(queue: list[dict], gate_reports: list[dict]) -> list[dict]:
    """Join each gate report to its posting facts and route it. A posting the model never returned a
    report for is kept as 'unread', so a failed call shows up in the report instead of vanishing."""
    by_id = {g["job_id"]: g for g in gate_reports}
    routed = []
    for p in queue:
        g = by_id.get(p["id"])
        # "location_card", not "location": that name is taken by the location gate in the report
        facts = {"job_id": p["id"], "url": p["url"], "location_card": p["location"], "posted": p["posted"],
                 "applicants": p.get("applicants"), "source": p["source"], "card_only": p.get("card_only")}
        if not g:
            routed.append({**facts, "employer": p["employer"], "title": p["title"], "route": "unread",
                           "route_reason": "no gate report came back", "unclear": [], "day_to_day_craft": "",
                           "why_it_fits": ""})
            continue
        where, why = pipeline.route(g)
        routed.append({**g, **facts, "route": where, "route_reason": why,
                       "unclear": pipeline.unclear_gates(g)})
    return routed


# ---------------------------------------------------------------- formatting helpers
def pay_text(r: dict) -> str:
    lo, hi, per = r.get("pay_min"), r.get("pay_max"), r.get("pay_period")
    if not hi and not lo:
        return "pay not posted"
    fmt = (lambda x: f"${x:,.0f}") if per == "year" else (lambda x: f"${x:,.2f}".replace(".00", ""))
    span = fmt(lo) if lo == hi or not hi else (f"{fmt(lo)} to {fmt(hi)}" if lo else f"up to {fmt(hi)}")
    return f"{span} {'a year' if per == 'year' else 'an hour' if per == 'hour' else ''}".strip()


def _gates(r: dict) -> str:
    return " · ".join(f'{g} {r[g]["result"].upper()} ("{r[g]["evidence"][:90]}")'
                      for g in ("craft", "travel", "clearance", "location", "employment"))


def _job_block(n: int, r: dict, pick: dict | None) -> str:
    meta = [r["url"] or "(no url)", r["location_card"], pay_text(r), f"posted {r['posted'] or 'undated'}"]
    if r.get("applicants"):
        meta.append(f"{r['applicants']} applicants")
    lines = [f"### {n}. {r['employer']}, {r['title']}",
             f"`{r['job_id']}` · " + " · ".join(meta) + (" · **card only, not read in full**" if r.get("card_only") else ""),
             "", f"**Gates:** {_gates(r)}", "", f"**The craft:** {r['day_to_day_craft']}"]
    if pick:
        lines += ["", f"**Why now:** {pick['why_now']}", "", f"**Next step:** {pick['next_step']}"]
    if r["unclear"]:
        lines += ["", f"**Unclear, check before applying:** {', '.join(r['unclear'])}"]
    if r.get("red_flags"):
        lines += ["", "**Red flags:** " + "; ".join(r["red_flags"])]
    return "\n".join(lines)


def _ordered(routed: list[dict], route: str, picks: list[dict]) -> list[tuple]:
    """The sweep lead's order first, then anything it left out (never drop a passing job)."""
    pool = {r["job_id"]: r for r in routed if r["route"] == route}
    out = [(pool.pop(p["job_id"]), p) for p in picks if p["job_id"] in pool]
    return out + [(r, None) for r in sorted(pool.values(), key=lambda r: r["posted"] or "", reverse=True)]


# ---------------------------------------------------------------- the two reports
def write_reports(s: dict) -> tuple[Path, Path]:
    """s is the finished sweep: front, queue, routed, pipeline, rechecks, recs, estimate, approved."""
    out = sources.out_dir(s["front"]["live"], s["framework"])
    out.mkdir(parents=True, exist_ok=True)
    day = s["date"]
    f, recs, routed = s["front"], s.get("recs") or {}, s["routed"]
    b = s["queue"].get("buckets", f["buckets"])   # board rows plus the alert and Indeed newcomers
    mode = "live boards" if f["live"] else "fixtures (fictional employers)"
    counts = (f"{len(f['crawl']['rows'])} board rows from {len(f['crawl'].get('boards_live', [])) or 'fixture'} boards; "
              f"{len(f['off_title'])} off-title; {len(f['seen_rows'])} seen in an earlier sweep; "
              f"{len(f['older'])} older than the cut; buckets fed {len(b['fed'])}, wrong {len(b['wrong'])}, "
              f"far {len(b['far'])}, keep {len(b['keep'])}; {len(s['queue']['dupes'])} duplicates across sources; "
              f"{len(s['queue']['knocked_out'])} knocked out by the precheck; "
              f"**{len(s['queue']['to_read'])} {'read by the model' if s['approved'] else 'queued for the model'}**.")
    main = [r for r in routed if r["route"] == "main"]
    bridge = [r for r in routed if r["route"] == "bridge"]

    md = [f"# Fresh sweep {day} ({s['framework']} version, cut date {f['cut']})", "",
          f"Source: {mode}. Model: {s['model']}. {counts}", ""]
    if not s["approved"]:
        md += ["**The model steps did not run: the cost estimate was declined.** The no-model half is below; "
               "the postings queued for reading are listed in section 4. Nothing was marked as seen, so the next "
               "sweep starts from the same cut date and sees these postings again.", ""]
    if recs.get("headline"):
        md += [f"**Headline.** {recs['headline']}", ""]
    md += ["---", "", "## 1. ACT NOW, in this order", ""]
    acts = _ordered(routed, "main", recs.get("act_now", []))
    md += [_job_block(i, r, p) + "\n" for i, (r, p) in enumerate(acts, 1)] or ["Nothing passes every main gate this sweep.", ""]

    md += ["## 2. Pipeline", ""]
    md += [f"- {c}" for c in s["pipeline_changes"]] or ["- No employer mail since the last sweep."]
    md += ["", "| Employer | Role | Applied | Status |", "|---|---|---|---|"]
    md += [f"| {p['employer']} | {p['role']} | {p['applied']} | {p['status']} |" for p in s["pipeline"]]
    md += ["", "## 3. Rechecks carried from the last sweep", ""]
    md += [f"- **{x['status']}**: {x['item']} ({x['evidence']})" for x in s["rechecks"]] or ["- Nothing carried."]
    md += ["", "## 4. Watch list", ""]
    md += [f"- {w}" for w in recs.get("watch", [])]
    md += [f"- Not read ({r['route_reason']}), carried to the next sweep: {r['employer']}, {r['title']} `{r['job_id']}`"
           for r in routed if r["route"] == "unread"]
    if not s["approved"]:
        md += [f"- Queued, not read: {r['employer']}, {r['title']} `{r['id']}`" for r in s["queue"]["to_read"]]

    md += ["", "## 5. Discarded this sweep, by gate", ""]
    for gate in pipeline.HARD_GATES:
        gone = [r for r in routed if r["route"] == "discard" and r["route_reason"].startswith(gate)]
        if gone:
            md += [f"**{gate}** ({len(gone)})"] + [f"- {r['employer']}, {r['title']}: {r['route_reason']}" for r in gone] + [""]
    if s["queue"]["knocked_out"]:
        md += [f"**precheck** ({len(s['queue']['knocked_out'])}, no model call needed)"]
        md += [f"- {r['employer']}, {r['title']}: {r['reason']}" for r in s["queue"]["knocked_out"]] + [""]
    for name, why in (("fed", "federal names or clearance words in the card"), ("wrong", "wrong discipline by title"),
                      ("far", "not remote in the US and too far from home")):
        if b[name]:
            md += [f"**{name}**: {why} ({len(b[name])})"] + [f"- {r['employer']}, {r['title']} ({r['location']})" for r in b[name]] + [""]

    est = s["estimate"]
    md += ["## 6. Method and cost", "",
           f"- Framework: {s['framework']}. Model: {s['model']}.",
           f"- Estimate shown before the model ran: {est['calls']} calls, about {est['tokens_in']:,} input and "
           f"{est['tokens_out']:,} output tokens, about ${est['dollars']}" + ("" if est["known_price"] else " (price unknown for this model, Opus rates used)") + ".",
           f"- Boards live: {', '.join(f['crawl'].get('boards_live', [])) or 'fixture file'}.",
           f"- Boards dead: {', '.join(f['crawl'].get('boards_dead', [])) or 'none'}.",
           f"- Inbox: {len(f['inbox'])} mails. Indeed: {len(f['indeed'])} cards (card only).",
           f"- Next sweep's cut date: " + (f"{day}." if s["approved"] else f"{f['cut']} (unchanged: the estimate was declined)."), ""]
    main_path = out / f"SWEEP-{day}.md"
    main_path.write_text("\n".join(md), encoding="utf-8")

    br = [f"# Bridge sweep {day} ({s['framework']} version, cut date {f['cut']})", "",
          "Same crawl, relaxed gates: hourly, part time, contract, fixed term, freelance and pay under the floor are in. "
          "Still out: any clearance line, and anything outside the discipline.", "",
          "## 1. Bridge picks, in order", ""]
    picks = _ordered(routed, "bridge", recs.get("bridge_picks", []))
    br += [_job_block(i, r, p) + "\n" for i, (r, p) in enumerate(picks, 1)] or ["No bridge items this sweep.", ""]
    bridge_path = out / f"BRIDGE-SWEEP-{day}.md"
    bridge_path.write_text("\n".join(br), encoding="utf-8")
    # The raw verdicts, next to the reports: tests/score.py marks a run on the invented data with them.
    raw = {"date": day, "framework": s["framework"], "model": s["model"], "routed": routed,
           "changes": s["pipeline_changes"], "rechecks": s["rechecks"], "recs": recs}
    (out / f"results-{day}.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
    return main_path, bridge_path


# ---------------------------------------------------------------- step 13: rotate
DATED = re.compile(r"^(BRIDGE-)?SWEEP-(\d{4}-\d{2}-\d{2})\.md$")


def rotate(folder: Path) -> list[str]:
    """Keep exactly the newest SWEEP and BRIDGE-SWEEP pair at the top; move older dated reports into
    sweeps/, never overwriting; warn when the newest date is missing one of its two reports."""
    found = [(m.group(2), p) for p in folder.glob("*.md") if (m := DATED.match(p.name))]
    if not found:
        return []
    newest = max(d for d, _ in found)
    notes, archive = [], folder / "sweeps"
    for d, p in found:
        if d < newest:
            archive.mkdir(exist_ok=True)
            dest = archive / p.name
            n = 2
            while dest.exists():
                dest = archive / f"{p.stem}-{n}{p.suffix}"
                n += 1
            shutil.move(str(p), dest)
            notes.append(f"moved {p.name} to sweeps/")
    names = {p.name for d, p in found if d == newest}
    for want in (f"SWEEP-{newest}.md", f"BRIDGE-SWEEP-{newest}.md"):
        if want not in names:
            notes.append(f"WARNING: {want} is missing; a sweep is not finished until both reports exist")
    return notes


# ---------------------------------------------------------------- step 13 too: state for the next sweep
def save_state(s: dict) -> Path | None:
    """What the next sweep starts from. Two rules keep a posting from being lost between sweeps:
    - a declined run changes nothing: nobody read the postings, so the cut date, the seen ids and the carried
      rechecks stay as they were, and the next sweep sees the same postings again;
    - a posting the model was asked to read but no usable report came back for ('unread') is not marked seen.
      Its id goes to carry_ids, and the next sweep reads it whatever its posting date.
    The rechecks carry over unchanged when there is no synthesis to replace them."""
    f = s["front"]
    if not s["approved"]:
        return None
    last = f["last"]
    unread = {r["job_id"] for r in s["routed"] if r["route"] == "unread"}
    seen = (set(last.get("seen_ids", [])) | {r["id"] for r in pipeline.all_rows(f)}) - unread
    recs = s.get("recs")
    return sources.save_sweep_state(f["live"], s["framework"], {
        "date": s["date"], "seen_ids": sorted(seen), "carry_ids": sorted(unread),
        "rechecks": recs.get("watch", []) if recs else last.get("rechecks", []),
        "pipeline": s["pipeline"]})


def today() -> str:
    return datetime.date.today().isoformat()


def assemble(framework: str, model: str, front: dict, estimate: dict, approved: bool, queue: dict | None = None,
             routed: list | None = None, pipeline_now: list | None = None, changes: list | None = None,
             rechecks: list | None = None, recs: dict | None = None) -> dict:
    """Pack one finished sweep for write_reports(). On the declined path only front and estimate exist."""
    return {"framework": framework, "model": model, "date": today(), "front": front, "estimate": estimate,
            "approved": approved, "queue": queue or pipeline.build_queue(front, []), "routed": routed or [],
            "pipeline": pipeline_now if pipeline_now is not None else front["last"].get("pipeline", []),
            "pipeline_changes": changes or [], "rechecks": rechecks or [], "recs": recs}


def finish(s: dict) -> list[Path]:
    """Steps 12 and 13 in one call, for the versions that do not make them separate nodes."""
    paths = list(write_reports(s))
    for note in rotate(paths[0].parent):
        print("  rotate:", note)
    save_state(s)
    return paths
