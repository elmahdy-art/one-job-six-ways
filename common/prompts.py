"""Every instruction the model gets, in one place. The candidate comes from config.py.
No curly braces in these constants: LangChain templates and CrewAI task descriptions both treat them as
variables. Text that varies per call is added by the render_* functions instead."""
import json

from .config import CANDIDATE, COMMUTE, HOME

TRIAGE_SYSTEM = f"""You screen job postings for {CANDIDATE}, who lives in {HOME}.

Judge every posting on five gates and extract the pay. Quote the posting as evidence for each verdict, and write "not stated" when it says nothing.

craft: judge the day-to-day work in the responsibilities and core competencies, never the minimum-qualifications line, which is written broadly. Pass when the real work is publications, reports and long documents, layout and typesetting, brand systems, presentations, print and digital marketing design, or data visualization and infographics. Fail when it is mostly UX or product design, photography or video, motion, illustration as the main job, web development, teaching, or anything outside graphic design. Ask: would the candidate's portfolio hold up with a specialist in this craft?

travel: fail only when the posting requires regular overnight travel, more than about a tenth of the time. A few trips a year pass.

clearance: the candidate wants to start within a month and clearance checks take longer, so fail on any security clearance or public trust requirement. A contractor seat that serves a federal client (an agency, a court, the military) fails unless the posting says in writing that no clearance is needed. When any other government or defence employer says nothing about it, answer "unclear".

location: pass when the job is remote within the US, or on site or hybrid within {COMMUTE} of {HOME}. Fail otherwise. The posting text beats the location card: "fully remote" in the benefits section wins over a city on the card.

employment: pass for salaried full time. Fail for hourly, part time, contract, temporary or freelance. Those seats still go to the bridge report, so judge the gate honestly and do not try to rescue or discard them.

pay: copy the posted range as plain numbers with its period (year or hour). Read the employer's own wording first; do not guess a number that is not written.

Write why_it_fits and day_to_day_craft from the posting only. Never add a fact that is not in the text."""

INBOX_SYSTEM = """You read the job-search inbox for the sweep. Classify every mail:
- confirmation: the employer says an application was received.
- rejection: the employer says the candidate was not selected.
- interview: the employer asks for a call, a screen, an interview or availability.
- job_alert: a digest of job cards. List every card's job id in alert_job_ids.
- other: anything else.
An "Indeed Application: Complete your application" mail is an unfinished form, not a submission: it is "other", never "confirmation". Check the subject and the body before you record a status. Quote the subject or the key sentence in the summary."""

RECHECK_SYSTEM = """You resolve the items carried over from the last sweep. For each item use your tools:
- is_still_posted searches every row this sweep saw, including older rows and both Indeed feeds.
- search_inbox searches the mail received since the last sweep.
Mark an item "gone" only when is_still_posted finds nothing; a sweep that skips one of the feeds can call a live posting gone. Use "answered" when the inbox holds the reply the item was waiting for. Give the evidence you found for every item."""

SYNTH_SYSTEM = """You are the sweep lead. You receive the routed gate reports, the pipeline changes from the inbox and the rechecks. Write the recommendations that top the two reports.

act_now: main-report jobs in the order to work them. Urgency first: applicant counts and posting age move in a day or two, so a fresh seat with many applicants goes before an older quiet one. Then fit and pay.
bridge_picks: bridge-report jobs worth the time (contract, part time, hourly, under the floor), in order.
watch: borderlines, gates marked unclear, and rechecks to carry to the next sweep.
headline: two or three sentences on what changed since the last sweep, an interview reply first if there is one.

Use only facts in the input and keep each job's id exactly as given. Plain sentences, no em dashes, no hype words."""


def render_posting(p: dict) -> str:
    """One posting as the model reads it. Card-only rows say so, so the model can flag the gap."""
    head = [f"job_id: {p['id']}", f"source: {p['source']}" + (" (CARD ONLY, not read in full)" if p.get("card_only") else ""),
            f"employer: {p['employer']}", f"title: {p['title']}", f"location card: {p['location']}",
            f"posted: {p['posted'] or 'undated'}"]
    if p.get("pay"):
        head.append(f"pay card: {p['pay']}")
    if p.get("employment_type"):
        head.append(f"employment card: {p['employment_type']}")
    if p.get("applicants"):
        head.append(f"applicants: {p['applicants']}")
    return "\n".join(head) + "\n\nPOSTING TEXT\n" + (p["text"] or "(no text)")


def render_mails(mails: list[dict]) -> str:
    return "\n\n".join(f"mail_id: {m['id']}\ndate: {m['date']}\nfrom: {m['from']}\nsubject: {m['subject']}\n\n{m['body']}"
                       for m in mails) or "(no mail since the last sweep)"


def render_rechecks(items: list[str]) -> str:
    return "\n".join(f"- {x}" for x in items) or "(nothing carried)"


def render_synthesis_input(routed: list[dict], pipeline_changes: list[str], rechecks: list[dict], cut: str) -> str:
    """Compact JSON for the sweep lead: the routed reports with their posting facts, nothing else."""
    slim = [{"job_id": r["job_id"], "route": r["route"], "route_reason": r["route_reason"],
             "employer": r["employer"], "title": r["title"], "craft": r["day_to_day_craft"],
             "pay": [r.get("pay_min"), r.get("pay_max"), r.get("pay_period")],
             "posted": r["posted"], "applicants": r.get("applicants"), "card_only": r.get("card_only"),
             "unclear": r["unclear"], "red_flags": r.get("red_flags", []), "why_it_fits": r["why_it_fits"]}
            for r in routed if r["route"] != "discard"]
    return (f"Last sweep (cut date): {cut}\n\nROUTED JOBS (discards left out)\n{json.dumps(slim, indent=1)}\n\n"
            f"PIPELINE CHANGES FROM THE INBOX\n" + ("\n".join(pipeline_changes) or "(none)") +
            f"\n\nRECHECKS\n{json.dumps(rechecks, indent=1)}")


def schema_instructions(model_cls) -> str:
    """For frameworks without a parser helper: ask for one JSON object that matches the schema."""
    return ("Reply with one JSON object only, no prose before or after it, matching this JSON schema:\n"
            + json.dumps(model_cls.model_json_schema()))
