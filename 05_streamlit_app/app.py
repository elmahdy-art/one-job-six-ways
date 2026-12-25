"""A local web page for the sweep, built with Streamlit on top of the LangGraph version (02).

What the page does:
- Run sweep           runs steps 1 to 4 and stops at the cost gate (the graph pauses itself there)
- Approve or Decline  resumes the paused graph with your answer
- a live step list    graph.stream() reports each step as it finishes
- the results         act-now cards, then both reports exactly as they were saved to disk

What this file teaches about Streamlit:
- the script reruns from the top on every click, so anything that must survive a click lives in
  st.session_state (which screen you are on, the paused run's id, the step list)
- st.cache_resource keeps one object alive across reruns: here the compiled graph, whose checkpointer
  remembers the paused run between the Run click and the Approve click
- layout pieces: st.sidebar, st.columns, st.metric, st.status, st.tabs, st.container(border=True)

Run from the project folder (the theme in .streamlit/config.toml only applies from there):
    python -m streamlit run 05_streamlit_app/app.py
"""
import importlib.util
import os
import sys
import uuid
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from langgraph.types import Command  # noqa: E402

from common import config, report  # noqa: E402

FRAMEWORK = "streamlit"   # reports go to output/<fixtures|live>/streamlit/
STEPS = {                 # graph node -> what it did, in the README's step numbers
    "collect": "Steps 1 to 4: last sweep's state loaded, boards crawled, new rows sorted",
    "read_inbox": "Step 6: inbox read",
    "recheck": "Step 7: items carried from the last sweep rechecked",
    "queue": "Step 8: postings queued for reading",
    "gate_check": "Step 9: checked against the gates",
    "route": "Step 10: every job sorted into act now, bridge or set aside",
    "synthesize": "Step 11: recommendations written",
    "write_reports": "Steps 12 and 13: both reports saved",
}

st.set_page_config(page_title="Job sweep", layout="wide")
ss = st.session_state
ss.setdefault("stage", "start")   # start -> gate -> done
ss.setdefault("log", [])
ss.setdefault("thread", None)


@st.cache_resource
def load_graph():
    """Import 02_langgraph/sweep_graph.py and compile its graph once. A folder name that starts with a
    digit cannot be imported the usual way, hence importlib."""
    spec = importlib.util.spec_from_file_location("sweep_graph", ROOT / "02_langgraph" / "sweep_graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build()


def has_key() -> bool:
    return bool(os.getenv("OPENAI_API_KEY" if config.PROVIDER == "openai" else "ANTHROPIC_API_KEY"))


def md(text: str) -> str:
    """Streamlit reads $...$ as maths and drops the dollar signs; escape them so pay shows as money."""
    return str(text).replace("$", "\\$")


def describe(node: str, update: dict) -> str:
    update = update or {}
    if node == "cost_gate":
        return "Step 5: cost approved" if update.get("approved") else "Step 5: cost declined, model steps skipped"
    if node == "gate_check":
        done = update.get("gate_reports") or []
        return (f"{STEPS[node]}: {done[0]['employer']}, {done[0]['title']}" if done
                else f"{STEPS[node]}: one posting failed and will show as not read")
    return STEPS.get(node, node)


def run_graph(payload, box) -> None:
    """Stream the graph and write one line per finished step. It stops by itself at the cost gate."""
    for chunk in load_graph().stream(payload, ss.thread, stream_mode="updates"):
        for node, update in chunk.items():
            if node != "__interrupt__":
                line = describe(node, update)
                ss.log.append(line)
                box.write(md("✓ " + line))


def run_step(label: str, done_label: str, payload, next_stage: str) -> None:
    """Run part of the graph inside a status box; on an error, show it and stay on this screen."""
    with st.status(label, expanded=True) as box:
        for line in ss.log:
            box.write(md("✓ " + line))
        try:
            run_graph(payload, box)
        except Exception as e:  # an API error, a bad key, no network: show it, keep the page usable
            box.update(label="The sweep stopped with an error", state="error")
            st.error(f"{type(e).__name__}: {e}")
            return
        box.update(label=done_label, state="complete")
    ss.stage = next_stage
    st.rerun()


def cards(picks: list, routed: list, route: str) -> None:
    """One card per job, in the sweep lead's order, then any passing job it left out."""
    pool = {r["job_id"]: r for r in routed if r["route"] == route}
    why = {p["job_id"]: p for p in picks if p["job_id"] in pool}
    order = list(why) + [j for j in pool if j not in why]
    if not order:
        st.write("Nothing here this sweep.")
        return
    for n, jid in enumerate(order, 1):
        r, p = pool[jid], why.get(jid)
        with st.container(border=True):
            st.markdown(md(f"**{n}. {r['employer']}**, {r['title']}"))
            facts = [f"listed as {r['location_card']}" if r.get("location_card") else "", report.pay_text(r),
                     f"posted {r['posted'] or 'undated'}", f"{r['applicants']} applicants" if r.get("applicants") else "",
                     "from the Indeed card only, full posting not read" if r.get("card_only") else ""]
            st.caption(md(" · ".join(x for x in facts if x)))
            if p:
                st.markdown(md(f"**Why now:** {p['why_now']}"))
                st.markdown(md(f"**Next step:** {p['next_step']}"))
            if r["unclear"]:
                st.warning("Check before applying: " + ", ".join(r["unclear"]))
            with st.expander("What each gate found in the posting"):
                for g in ("craft", "travel", "clearance", "location", "employment"):
                    st.markdown(md(f"**{g.capitalize()}:** {r[g]['result']}, \"{r[g]['evidence']}\""))
            if r.get("url"):
                st.link_button("Open the posting", r["url"])


# ------------------------------------------------------------------ the page
st.title("Job sweep")
st.write("Runs your fresh sweep with LangGraph: it reads the job boards, checks every new posting against "
         "your gates, and writes the two reports with the jobs to act on first.")
st.caption({"start": "Pick the data on the left, then press Run sweep.",
            "gate": "Read the estimate, then approve or decline. Nothing has been spent yet.",
            "done": "Your results. Both reports are also saved as files; the Steps tab says where."}[ss.stage])

with st.sidebar:
    st.header("Settings")
    data = st.radio("Data", ["Invented data (no real employers)", "Live job boards"], key="data",
                    disabled=ss.stage != "start")
    st.write(f"Model: `{config.MODEL}`")
    if os.getenv("JOBSEARCH_DEMO"):
        st.caption("The demo launcher sets the model. For real runs, change it in .env and restart the app.")
        st.info("Demo mode: a fake Claude on this computer answers from the answer key. Nothing is spent.")
    else:
        st.caption("Change the model in the .env file, then restart the app.")
    if not os.getenv("JOBSEARCH_DEMO") and not has_key():
        st.warning("No API key in .env. The sweep runs up to the cost gate; approving needs a key.")
    st.divider()
    if st.button("Start over", disabled=ss.stage == "start"):
        ss.stage, ss.log, ss.thread = "start", [], None
        st.rerun()

if ss.stage == "start":
    if st.button("Run sweep", type="primary", key="run"):
        ss.live = data == "Live job boards"
        ss.thread = {"configurable": {"thread_id": f"app-{uuid.uuid4().hex[:8]}"}}
        ss.log = []
        run_step("Reading the boards, the inbox and the Indeed cards...", "Paused at the cost gate",
                 {"live": ss.live, "framework": FRAMEWORK}, "gate")

elif ss.stage == "gate":
    values = load_graph().get_state(ss.thread).values
    est, front = values["estimate"], values["front"]
    b = front["buckets"]
    st.subheader("Approve the cost")
    st.write("Everything that needs no model is done. The next steps call the model. This is the most they "
             "should cost; nothing has been spent yet.")
    c = st.columns(4)
    c[0].metric("Model calls", est["calls"])
    c[1].metric("Tokens in", f"{est['tokens_in']:,}")
    c[2].metric("Tokens out", f"{est['tokens_out']:,}")
    c[3].metric("Cost, at most", f"${est['dollars']}")
    with st.container(border=True):
        st.write(f"From the job boards so far: {len(front['crawl']['rows'])} rows, {len(b['keep'])} new and in range, "
                 f"and set aside without a model: {len(b['fed'])} federal, {len(b['wrong'])} wrong discipline, "
                 f"{len(b['far'])} too far. Waiting to be read: {len(front['inbox'])} mails and "
                 f"{len(front['indeed'])} Indeed cards, which are sorted after you approve.")
    with st.expander("Steps finished so far"):
        for line in ss.log:
            st.write(md("✓ " + line))
    left, right, _ = st.columns([1, 1, 4])
    if left.button("Approve and run", type="primary", key="approve", disabled=not has_key()):
        run_step("Running the model steps...", "Sweep finished", Command(resume="yes"), "done")
    if right.button("Decline", key="decline"):
        run_step("Writing the reports without the model...", "Reports written", Command(resume="no"), "done")

else:
    values = load_graph().get_state(ss.thread).values
    recs, routed = values.get("recs") or {}, values.get("routed", [])
    paths = [Path(p) for p in values.get("paths", [])]
    if recs.get("headline"):
        st.info(recs["headline"])
    elif not values.get("approved"):
        st.warning("The cost was declined, so only the steps that need no model ran. "
                   "The reports list the postings that would have been read.")

    queue = values.get("queue") or {}
    buckets = queue.get("buckets", values["front"]["buckets"])
    gone = (sum(r["route"] == "discard" for r in routed) + len(queue.get("knocked_out", []))
            + sum(len(buckets[k]) for k in ("fed", "wrong", "far")))
    c = st.columns(4)
    c[0].metric("Act now", sum(r["route"] == "main" for r in routed))
    c[1].metric("Bridge", sum(r["route"] == "bridge" for r in routed))
    c[2].metric("Set aside", gone)
    c[3].metric("Pipeline changes", len(values.get("changes") or []))

    tabs = st.tabs(["Act now", "Bridge", "Sweep report", "Bridge report", "Steps"])
    with tabs[0]:
        cards(recs.get("act_now", []), routed, "main")
    with tabs[1]:
        cards(recs.get("bridge_picks", []), routed, "bridge")
    for tab, path in zip(tabs[2:4], paths):
        with tab:
            text = path.read_text(encoding="utf-8")
            st.download_button(f"Download {path.name}", text, file_name=path.name, key=f"dl-{path.name}")
            st.markdown(md(text))
    with tabs[4]:
        st.caption("Listed in the order they finished. Steps 6 and 7 run at the same time, so either can finish first.")
        for line in ss.log:
            st.write(md("✓ " + line))
        if paths:
            st.caption(f"Saved in {paths[0].parent}")
