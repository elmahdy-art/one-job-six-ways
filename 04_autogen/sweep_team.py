"""The fresh sweep with AutoGen AgentChat (autogen-agentchat 0.4 and later).

What this file teaches:
- AssistantAgent          an agent is a model client, a system message and optional tools
- tools as plain functions AutoGen reads the type hints and docstring to build the tool schema
- async + asyncio.gather  agents are async, so independent agents simply run at the same time
- a team                  RoundRobinGroupChat: the sweep lead drafts, a skeptic checks every claim against
                          the posting text, the lead revises; they take turns until the skeptic says VERIFIED
- termination conditions  TextMentionTermination | MaxMessageTermination: how a conversation knows to stop
- Console                 streams the team's conversation to your terminal as it happens

The skeptic is there because one agent alone can miss things, such as a card that names a city while the
posting says "Fully remote". Here a second agent
checks the lead's picks against the postings before anything is written.

    python 04_autogen/sweep_team.py
    python 04_autogen/sweep_team.py --live --yes
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autogen_agentchat.agents import AssistantAgent  # noqa: E402
from autogen_agentchat.conditions import MaxMessageTermination, TextMentionTermination  # noqa: E402
from autogen_agentchat.teams import RoundRobinGroupChat  # noqa: E402
from autogen_agentchat.ui import Console  # noqa: E402

from common import cli, config, pipeline, prompts, report  # noqa: E402
from common.schemas import GateReport, InboxDigest, Rechecks, Recommendations  # noqa: E402
from common.tools import make_recheck_tools, parse_json  # noqa: E402

FRAMEWORK = "autogen"


def make_client():
    """One model client for every agent. AutoGen needs model_info for a model name it does not know yet."""
    if config.PROVIDER == "openai":
        from autogen_ext.models.openai import OpenAIChatCompletionClient
        return OpenAIChatCompletionClient(model=config.MODEL)
    from autogen_ext.models.anthropic import AnthropicChatCompletionClient
    client = AnthropicChatCompletionClient(
        model=config.MODEL, max_tokens=config.MAX_TOKENS,
        model_info={"vision": True, "function_calling": True, "json_output": False, "structured_output": False,
                    "family": "unknown", "multiple_system_messages": False})
    # AutoGen 0.7.5 puts temperature=1.0 on every request. For Claude Opus 5.5 the API accepts only that value
    # on version 2023-06-01 (the one this SDK sends) and none at all on version 2026-10-21, so drop it here.
    send = client._client.messages.create

    async def send_without_temperature(**request):
        request.pop("temperature", None)
        return await send(**request)

    client._client.messages.create = send_without_temperature
    return client


def last_text(result) -> str:
    """The text of the last message in a TaskResult."""
    content = result.messages[-1].content
    return content if isinstance(content, str) else str(content)


async def ask_json(client, name: str, system: str, task: str, schema, tools=None):
    """One agent, one task, one JSON answer. A fresh agent per call, so no memory leaks between postings."""
    agent = AssistantAgent(name, model_client=client, system_message=system + "\n\n" + prompts.schema_instructions(schema),
                           tools=tools or [], reflect_on_tool_use=bool(tools), max_tool_iterations=6 if tools else 1)
    result = await agent.run(task=task)
    return parse_json(last_text(result), schema)


async def main():
    args = cli.parse(FRAMEWORK)
    client = make_client()

    # Steps 1 to 4, no model
    front = pipeline.front_half(args.live, FRAMEWORK)
    estimate = pipeline.estimate_for(front, config.MODEL, overhead=2.0)

    # Step 5, the human gate
    if not cli.approve(estimate, FRAMEWORK, args.yes):
        return report.finish(report.assemble(FRAMEWORK, config.MODEL, front, estimate, False))

    # Steps 6 and 7 at the same time: the inbox clerk and the recheck agent (which calls tools)
    is_still_posted, search_inbox = make_recheck_tools(pipeline.all_rows(front), front["inbox"])
    inbox, rechecks = await asyncio.gather(
        ask_json(client, "inbox_clerk", prompts.INBOX_SYSTEM, prompts.render_mails(front["inbox"]), InboxDigest),
        ask_json(client, "recheck_scout", prompts.RECHECK_SYSTEM, prompts.render_rechecks(front["last"].get("rechecks", [])),
                 Rechecks, tools=[is_still_posted, search_inbox]))
    print(f"inbox: {len(inbox.items)} mails classified; rechecks: {len(rechecks.results)} resolved")

    # Step 8, no model, then step 9: one gate-check agent per posting, at most four at a time
    queue = pipeline.build_queue(front, [i for m in inbox.items for i in m.alert_job_ids])
    limit = asyncio.Semaphore(4)

    async def gate_check(p):
        async with limit:
            try:
                r = await ask_json(client, "posting_reader", prompts.TRIAGE_SYSTEM, prompts.render_posting(p), GateReport)
                print(f"  gate check done: {p['employer']}, {p['title']}")
                return {**r.model_dump(), "job_id": p["id"]}
            except Exception as e:
                print(f"  ! {p['id']} failed: {str(e)[:120]}")
                return None

    reports = [r for r in await asyncio.gather(*[gate_check(p) for p in queue["to_read"]]) if r]

    # Step 10, no model: code routes; the pipeline moves with the inbox
    routed = report.route_all(queue["to_read"], reports)
    pipeline_now, changes = pipeline.update_pipeline(front["last"].get("pipeline", []), [m.model_dump() for m in inbox.items])
    recheck_list = [r.model_dump() for r in rechecks.results]

    # Step 11, a TEAM: the lead drafts, the skeptic verifies against the posting text, they take turns
    by_id = {p["id"]: p for p in queue["to_read"]}

    def read_posting(job_id: str) -> str:
        """Return the full text of one posting by its job id, to check a claim against it."""
        return prompts.render_posting(by_id[job_id]) if job_id in by_id else f"No posting with id {job_id}"

    lead = AssistantAgent("sweep_lead", model_client=client,
                          system_message=prompts.SYNTH_SYSTEM + "\n\nWhen the skeptic lists problems, send the whole "
                          "corrected JSON again.\n\n" + prompts.schema_instructions(Recommendations))
    skeptic = AssistantAgent("skeptic", model_client=client, tools=[read_posting], reflect_on_tool_use=True,
                             max_tool_iterations=10,
                             system_message="You verify the sweep lead's recommendations. For every job in act_now and "
                             "bridge_picks, read the posting with read_posting and check that each claim (location, pay, "
                             "remote, urgency) is in the posting text. The posting text beats any card. List every "
                             "unsupported claim for the lead to fix. When every claim is supported, reply with the "
                             "single word VERIFIED.")
    stop = TextMentionTermination("VERIFIED", sources=["skeptic"]) | MaxMessageTermination(8)
    team = RoundRobinGroupChat([lead, skeptic], termination_condition=stop)
    task = prompts.render_synthesis_input(routed, changes, recheck_list, front["cut"])
    result = await Console(team.run_stream(task=task))

    lead_says = [m for m in result.messages if m.source == "sweep_lead"]
    recs = parse_json(lead_says[-1].content, Recommendations).model_dump()
    if "VERIFIED" not in last_text(result):
        recs["watch"].append("The skeptic did not verify these recommendations within 8 messages; read them with care.")

    # Steps 12 and 13, no model
    sweep = report.assemble(FRAMEWORK, config.MODEL, front, estimate, True, queue, routed, pipeline_now, changes,
                            recheck_list, recs)
    paths = report.finish(sweep)
    await client.close()
    return paths


if __name__ == "__main__":
    for path in asyncio.run(main()):
        print("wrote", path)
