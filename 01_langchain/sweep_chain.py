"""The fresh sweep as ONE LangChain chain (LCEL).

What this file teaches, step by step:
- RunnableLambda             plain Python functions become chain links (crawl, diff, routing, reports)
- prompt | model | parser    one model step (the gate check, the inbox read, the synthesis)
- RunnablePassthrough.assign adds a key to the running dict; two keys in one assign run IN PARALLEL
- RunnableBranch             the fork after the cost gate (approved: model steps; declined: no-model reports)
- .batch()                   the same chain over many inputs at once (one gate check per posting)
- @tool + create_agent       the one place a model chooses its own tool calls (the rechecks)

In LangChain YOU fix the order of steps in code; the model only fills in the boxes. Compare with
LangGraph (02), where the order is a graph that can loop and pause.

    python 01_langchain/sweep_chain.py           # fixtures; asks before spending
    python 01_langchain/sweep_chain.py --live    # real job boards
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain.agents import create_agent  # noqa: E402
from langchain.chat_models import init_chat_model  # noqa: E402
from langchain_core.output_parsers import PydanticOutputParser  # noqa: E402
from langchain_core.prompts import ChatPromptTemplate  # noqa: E402
from langchain_core.runnables import RunnableBranch, RunnableLambda, RunnablePassthrough  # noqa: E402
from langchain_core.tools import tool  # noqa: E402

from common import cli, config, pipeline, prompts, report  # noqa: E402
from common.schemas import GateReport, InboxDigest, Rechecks, Recommendations  # noqa: E402
from common.tools import make_recheck_tools, parse_json  # noqa: E402

FRAMEWORK = "langchain"
ARGS = cli.parse(FRAMEWORK)

model = init_chat_model(config.MODEL, model_provider=config.PROVIDER, max_tokens=config.MAX_TOKENS)


def structured(system: str, schema):
    """prompt | model | parser. A PydanticOutputParser puts the JSON schema in the prompt and validates the
    reply. (with_structured_output() is the other way, but on Anthropic models it forces a tool call, and
    Claude Opus 5.5 rejects forced tool choice with a 400. The parser works on every model.)"""
    parser = PydanticOutputParser(pydantic_object=schema)
    prompt = ChatPromptTemplate.from_messages([("system", system), ("human", "{input}\n\n{format_instructions}")])
    return prompt.partial(format_instructions=parser.get_format_instructions()) | model | parser


gate_chain = structured(prompts.TRIAGE_SYSTEM, GateReport)
inbox_chain = structured(prompts.INBOX_SYSTEM, InboxDigest)
synth_chain = structured(prompts.SYNTH_SYSTEM, Recommendations)


# ------------------------------------------------------------------ the steps, each one a function of the dict
def collect(args: dict) -> dict:
    """Steps 1 to 4, no model: last sweep's state, crawl, title filter, diff by job id, buckets, inbox, Indeed."""
    front = pipeline.front_half(args["live"], FRAMEWORK)
    return {"front": front, "estimate": pipeline.estimate_for(front, config.MODEL)}


def cost_gate(s: dict) -> dict:
    """Step 5, the human gate: nothing is spent until you say yes."""
    return {**s, "approved": cli.approve(s["estimate"], FRAMEWORK, ARGS.yes)}


def recheck(s: dict) -> list:
    """Step 7, an AGENT: the model decides which tool to call for each carried item, and how often."""
    is_still_posted, search_inbox = make_recheck_tools(pipeline.all_rows(s["front"]), s["front"]["inbox"])
    agent = create_agent(model, tools=[tool(is_still_posted), tool(search_inbox)], system_prompt=prompts.RECHECK_SYSTEM)
    ask = prompts.render_rechecks(s["front"]["last"].get("rechecks", [])) + "\n\n" + prompts.schema_instructions(Rechecks)
    out = agent.invoke({"messages": [{"role": "user", "content": ask}]})
    for m in out["messages"]:  # print the tool calls so you can watch the agent work
        for call in getattr(m, "tool_calls", None) or []:
            print(f"  [recheck agent] {call['name']}({call['args']})")
    # .text joins the text blocks and skips the thinking blocks Claude's reply starts with
    return [r.model_dump() for r in parse_json(out["messages"][-1].text, Rechecks).results]


def queue_postings(s: dict) -> dict:
    """Step 8, no model: add the postings behind the alert cards the inbox read found, dedupe, precheck."""
    alert_ids = [i for m in s["inbox"]["items"] for i in m["alert_job_ids"]]
    return pipeline.build_queue(s["front"], alert_ids)


def read_postings(s: dict) -> list:
    """Step 9: one gate check per posting, four at a time, with .batch()."""
    todo = s["queue"]["to_read"]
    print(f"  reading {len(todo)} postings against the gates...")
    results = gate_chain.batch([{"input": prompts.render_posting(p)} for p in todo],
                               config={"max_concurrency": 4}, return_exceptions=True)
    reports = []
    for p, r in zip(todo, results):
        if isinstance(r, Exception):
            print(f"  ! {p['id']} failed: {str(r)[:120]}")  # it shows up as 'unread' in the report
            continue
        reports.append({**r.model_dump(), "job_id": p["id"]})  # trust our id, not the model's copy of it
    return reports


def route_and_track(s: dict) -> dict:
    """Step 10, no model: the model judged each gate, code applies the rules."""
    new_pipeline, changes = pipeline.update_pipeline(s["front"]["last"].get("pipeline", []), s["inbox"]["items"])
    return {"routed": report.route_all(s["queue"]["to_read"], s["gate_reports"]), "pipeline_now": new_pipeline,
            "changes": changes}


def synthesize(s: dict) -> dict:
    """Step 11: the sweep lead writes the order to work the jobs in."""
    t = s["tracked"]
    text = prompts.render_synthesis_input(t["routed"], t["changes"], s["rechecks"], s["front"]["cut"])
    return synth_chain.invoke({"input": text}).model_dump()


def write(s: dict) -> list:
    """Steps 12 and 13, no model: both reports, rotation, state for the next sweep."""
    t = s.get("tracked", {})
    sweep = report.assemble(FRAMEWORK, config.MODEL, s["front"], s["estimate"], s["approved"], s.get("queue"),
                            t.get("routed"), t.get("pipeline_now"), t.get("changes"), s.get("rechecks"), s.get("recs"))
    return report.finish(sweep)


# ------------------------------------------------------------------ the chain itself
inbox_step = RunnableLambda(lambda s: {"input": prompts.render_mails(s["front"]["inbox"])}) | inbox_chain \
    | RunnableLambda(lambda d: d.model_dump())

model_half = (
    RunnablePassthrough.assign(inbox=inbox_step, rechecks=RunnableLambda(recheck))   # parallel: inbox || rechecks
    | RunnablePassthrough.assign(queue=RunnableLambda(queue_postings))
    | RunnablePassthrough.assign(gate_reports=RunnableLambda(read_postings))
    | RunnablePassthrough.assign(tracked=RunnableLambda(route_and_track))
    | RunnablePassthrough.assign(recs=RunnableLambda(synthesize))
)

sweep_chain = (
    RunnableLambda(collect)
    | RunnableLambda(cost_gate)
    | RunnableBranch((lambda s: s["approved"], model_half), RunnablePassthrough())   # declined: straight to write
    | RunnableLambda(write)
)

if __name__ == "__main__":
    for path in sweep_chain.invoke({"live": ARGS.live}):
        print("wrote", path)
