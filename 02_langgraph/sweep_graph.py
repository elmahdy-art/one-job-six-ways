"""The fresh sweep as a LangGraph state graph.

What this file teaches:
- StateGraph + a typed state    every node reads the shared state and returns only the keys it changes
- a fan-out to two nodes        read_inbox and recheck run in the same step, in parallel
- a join                        queue waits until BOTH have finished (add_edge with a list)
- Send                          one gate_check node per posting, as many as the queue holds (map step)
- a reducer                     gate_reports uses operator.add, so the parallel results are appended
- interrupt() + a checkpointer  the cost gate pauses the graph, saves it, and resumes with your answer
- conditional edges             approved goes to the model steps, declined goes straight to the reports

The same steps as 01_langchain, but the order lives in the graph, not in your code, and the run can stop
and resume. A graph also prints itself: sweep_graph.mmd is the diagram (paste it into mermaid.live).

    python 02_langgraph/sweep_graph.py
    python 02_langgraph/sweep_graph.py --live --yes
"""
import operator
import sys
from pathlib import Path
from typing import Annotated, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain.agents import create_agent  # noqa: E402
from langchain.chat_models import init_chat_model  # noqa: E402
from langchain_core.output_parsers import PydanticOutputParser  # noqa: E402
from langchain_core.prompts import ChatPromptTemplate  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.graph import END, START, StateGraph  # noqa: E402
from langgraph.types import Command, Send, interrupt  # noqa: E402

from common import cli, config, pipeline, prompts, report  # noqa: E402
from common.schemas import GateReport, InboxDigest, Rechecks, Recommendations  # noqa: E402
from common.tools import make_recheck_tools, parse_json  # noqa: E402

FRAMEWORK = "langgraph"
model = init_chat_model(config.MODEL, model_provider=config.PROVIDER, max_tokens=config.MAX_TOKENS)


def structured(system: str, schema):
    """Same prompt | model | parser unit as the LangChain version: LangGraph nodes can use LangChain chains."""
    parser = PydanticOutputParser(pydantic_object=schema)
    prompt = ChatPromptTemplate.from_messages([("system", system), ("human", "{input}\n\n{format_instructions}")])
    return prompt.partial(format_instructions=parser.get_format_instructions()) | model | parser


gate_chain = structured(prompts.TRIAGE_SYSTEM, GateReport)
inbox_chain = structured(prompts.INBOX_SYSTEM, InboxDigest)
synth_chain = structured(prompts.SYNTH_SYSTEM, Recommendations)


class SweepState(TypedDict, total=False):
    live: bool
    framework: str     # the label on the reports and their folder; the Streamlit app passes its own
    front: dict
    estimate: dict
    approved: bool
    inbox: dict
    rechecks: list
    queue: dict
    gate_reports: Annotated[list, operator.add]   # reducer: parallel gate checks append, never overwrite
    routed: list
    pipeline_now: list
    changes: list
    recs: dict
    paths: list


# ------------------------------------------------------------------ nodes
def collect(state: SweepState) -> dict:
    """Steps 1 to 4, no model."""
    front = pipeline.front_half(state["live"], state.get("framework", FRAMEWORK))
    return {"front": front, "estimate": pipeline.estimate_for(front, config.MODEL)}


def cost_gate(state: SweepState) -> dict:
    """Step 5. interrupt() stops the graph here and hands the question to whoever called invoke().
    When the graph resumes, this node runs again from the top and interrupt() returns the answer,
    so keep anything expensive out of the lines above it."""
    answer = interrupt({"question": cli.show_estimate(state["estimate"], FRAMEWORK) + "\nRun the model steps? [y/N] "})
    return {"approved": str(answer).strip().lower() in ("y", "yes", "true")}


def read_inbox(state: SweepState) -> dict:
    """Step 6 (model): classify the mail and pull the job ids out of the alert digests."""
    digest = inbox_chain.invoke({"input": prompts.render_mails(state["front"]["inbox"])})
    return {"inbox": digest.model_dump()}


def recheck(state: SweepState) -> dict:
    """Step 7 (agent). create_agent() returns a compiled LangGraph graph of its own: a graph inside a node."""
    front = state["front"]
    is_still_posted, search_inbox = make_recheck_tools(pipeline.all_rows(front), front["inbox"])
    agent = create_agent(model, tools=[tool(is_still_posted), tool(search_inbox)], system_prompt=prompts.RECHECK_SYSTEM)
    ask = prompts.render_rechecks(front["last"].get("rechecks", [])) + "\n\n" + prompts.schema_instructions(Rechecks)
    out = agent.invoke({"messages": [{"role": "user", "content": ask}]})
    return {"rechecks": [r.model_dump() for r in parse_json(out["messages"][-1].text, Rechecks).results]}


def queue(state: SweepState) -> dict:
    """Step 8, no model. Runs only after BOTH read_inbox and recheck are done (the join below)."""
    alert_ids = [i for m in state["inbox"]["items"] for i in m["alert_job_ids"]]
    return {"queue": pipeline.build_queue(state["front"], alert_ids)}


def gate_check(payload: dict) -> dict:
    """Step 9, ONE posting. Send() gives this node its own small input instead of the whole state."""
    p = payload["posting"]
    try:
        r = gate_chain.invoke({"input": prompts.render_posting(p)})
        print(f"  gate check done: {p['employer']}, {p['title']}")
        return {"gate_reports": [{**r.model_dump(), "job_id": p["id"]}]}
    except Exception as e:  # one bad reply must not sink the sweep; it shows up as 'unread'
        print(f"  ! {p['id']} failed: {str(e)[:120]}")
        return {"gate_reports": []}


def route(state: SweepState) -> dict:
    """Step 10, no model: the model judged, code routes. Also moves the pipeline from the inbox read."""
    new_pipeline, changes = pipeline.update_pipeline(state["front"]["last"].get("pipeline", []), state["inbox"]["items"])
    return {"routed": report.route_all(state["queue"]["to_read"], state.get("gate_reports", [])),
            "pipeline_now": new_pipeline, "changes": changes}


def synthesize(state: SweepState) -> dict:
    """Step 11 (model): the order to work the jobs in."""
    text = prompts.render_synthesis_input(state["routed"], state["changes"], state["rechecks"], state["front"]["cut"])
    return {"recs": synth_chain.invoke({"input": text}).model_dump()}


def write_reports(state: SweepState) -> dict:
    """Steps 12 and 13, no model."""
    sweep = report.assemble(state.get("framework", FRAMEWORK), config.MODEL, state["front"], state["estimate"], state.get("approved", False),
                            state.get("queue"), state.get("routed"), state.get("pipeline_now"), state.get("changes"),
                            state.get("rechecks"), state.get("recs"))
    # The declined path builds its queue inside assemble(); keep it in the state so callers can read it back
    return {"paths": [str(p) for p in report.finish(sweep)], "queue": sweep["queue"]}


# ------------------------------------------------------------------ edges
def after_gate(state: SweepState):
    """Approved: two nodes at once (a list of names is a parallel fan-out). Declined: the no-model reports."""
    return ["read_inbox", "recheck"] if state["approved"] else "write_reports"


def fan_out(state: SweepState):
    """One Send per posting: LangGraph runs them in parallel and waits for all before 'route'."""
    todo = state["queue"]["to_read"]
    return [Send("gate_check", {"posting": p}) for p in todo] if todo else "route"


def build():
    g = StateGraph(SweepState)
    for name, fn in [("collect", collect), ("cost_gate", cost_gate), ("read_inbox", read_inbox), ("recheck", recheck),
                     ("queue", queue), ("gate_check", gate_check), ("route", route), ("synthesize", synthesize),
                     ("write_reports", write_reports)]:
        g.add_node(name, fn)
    g.add_edge(START, "collect")
    g.add_edge("collect", "cost_gate")
    g.add_conditional_edges("cost_gate", after_gate, ["read_inbox", "recheck", "write_reports"])
    g.add_edge(["read_inbox", "recheck"], "queue")                 # the join
    g.add_conditional_edges("queue", fan_out, ["gate_check", "route"])
    g.add_edge("gate_check", "route")
    g.add_edge("route", "synthesize")
    g.add_edge("synthesize", "write_reports")
    g.add_edge("write_reports", END)
    return g.compile(checkpointer=InMemorySaver())                 # the checkpointer is what makes interrupt() work


if __name__ == "__main__":
    args = cli.parse(FRAMEWORK)
    graph = build()
    Path(__file__).with_name("sweep_graph.mmd").write_text(graph.get_graph().draw_mermaid(), encoding="utf-8")

    thread = {"configurable": {"thread_id": f"sweep-{report.today()}"}}   # one saved run per thread id
    result = graph.invoke({"live": args.live}, thread)
    while "__interrupt__" in result:                                    # the graph paused at the cost gate
        question = result["__interrupt__"][0].value["question"]
        if args.yes:
            print(question + "yes (--yes)")
            answer = "yes"
        else:
            answer = input(question)
        result = graph.invoke(Command(resume=answer), thread)           # resume where it stopped
    for p in result.get("paths", []):
        print("wrote", p)
