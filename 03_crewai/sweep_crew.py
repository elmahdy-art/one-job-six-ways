"""The fresh sweep as a CrewAI Flow that runs three crews.

What this file teaches:
- Agent (role, goal, backstory)  each agent is a job title with its own rules; the backstory is its brief
- Task (description, expected_output, output_pydantic)  the work order and the shape of the result
- @tool                          functions an agent may call (the recheck scout: search rows, search mail)
- {placeholders} + inputs        the text an agent needs goes into its task description at kickoff
- async_execution=True           two tasks of one crew run side by side (inbox read || rechecks)
- kickoff_for_each               the same crew once per posting (the map step)
- Flow with @start/@listen/@router  the order of the crews, the cost gate as a router, state in a model

Three role agents start on your yes, then a lead writes the recommendations. CrewAI prints every agent's
reasoning and tool call (verbose=True), so you can read how each one got there.

    python 03_crewai/sweep_crew.py
    python 03_crewai/sweep_crew.py --live --yes
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crewai import LLM, Agent, Crew, Process, Task  # noqa: E402
from crewai.flow.flow import Flow, listen, or_, router, start  # noqa: E402
from crewai.tools import tool  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from common import cli, config, pipeline, prompts, report  # noqa: E402
from common.schemas import GateReport, InboxDigest, Rechecks, Recommendations  # noqa: E402
from common.tools import make_recheck_tools  # noqa: E402

FRAMEWORK = "crewai"
llm = LLM(model=f"{config.PROVIDER}/{config.MODEL}", max_tokens=config.MAX_TOKENS)

# Tools need this sweep's data; the flow fills DATA before any crew runs.
DATA: dict = {}

# Why the inbox clerk and the posting reader get their text through inputs instead of a tool: when an
# agent has exactly ONE tool, CrewAI 1.15 forces the model to call it (tool_choice "tool"), and Claude
# Opus 5.5 rejects forced tool choice with a 400. Agents with two or more tools are not forced.


@tool("Is still posted")
def is_still_posted(query: str) -> str:
    """Search every job row this sweep saw (all boards, older rows, both Indeed feeds, the alert postings)
    for an employer or a title. Returns the matching rows, or NOT FOUND."""
    return DATA["recheck_tools"][0](query)


@tool("Search inbox")
def search_inbox(query: str) -> str:
    """Search the mail received since the last sweep for a word or a name. Returns matching mails, or NO MAIL."""
    return DATA["recheck_tools"][1](query)


# ------------------------------------------------------------------ the agents
inbox_clerk = Agent(role="Inbox clerk", goal="Turn the job-search inbox into an accurate status record",
                    backstory=prompts.INBOX_SYSTEM, llm=llm, allow_delegation=False, verbose=True)
recheck_scout = Agent(role="Recheck scout", goal="Resolve every item carried over from the last sweep, with evidence",
                      backstory=prompts.RECHECK_SYSTEM, tools=[is_still_posted, search_inbox], llm=llm,
                      allow_delegation=False, verbose=True)
posting_reader = Agent(role="Posting reader", goal="Judge one posting against the candidate's gates, quoting the posting",
                       backstory=prompts.TRIAGE_SYSTEM, llm=llm, allow_delegation=False, verbose=True)
sweep_lead = Agent(role="Sweep lead", goal="Say which jobs to work first and why",
                   backstory=prompts.SYNTH_SYSTEM, llm=llm, allow_delegation=False, verbose=True)


def intake_crew() -> Crew:
    """Kick off with inputs mails= and rechecks=. The values are pasted into the descriptions once."""
    inbox_task = Task(description="Classify every mail received since the last sweep.\n\n{mails}",
                      expected_output="An InboxDigest with one item per mail", agent=inbox_clerk,
                      output_pydantic=InboxDigest, async_execution=True)   # runs alongside the next task
    recheck_task = Task(description="Resolve each of these items carried from the last sweep:\n{rechecks}",
                        expected_output="Rechecks with one result per item", agent=recheck_scout,
                        output_pydantic=Rechecks)
    return Crew(agents=[inbox_clerk, recheck_scout], tasks=[inbox_task, recheck_task],
                process=Process.sequential, verbose=True)


def screening_crew() -> Crew:
    task = Task(description="Judge this job posting on every gate in your brief. Use the job id exactly as given."
                            "\n\n{posting}",
                expected_output="A GateReport for job {job_id}", agent=posting_reader, output_pydantic=GateReport)
    return Crew(agents=[posting_reader], tasks=[task], process=Process.sequential, verbose=True)


def lead_crew() -> Crew:
    task = Task(description="Write the recommendations for this sweep from the material below.\n\n{sweep_input}",
                expected_output="Recommendations: headline, act_now, bridge_picks, watch", agent=sweep_lead,
                output_pydantic=Recommendations)
    return Crew(agents=[sweep_lead], tasks=[task], process=Process.sequential, verbose=True)


# ------------------------------------------------------------------ the flow
class SweepState(BaseModel):
    live: bool = False
    yes: bool = False
    approved: bool = False
    front: dict = {}
    estimate: dict = {}
    inbox: dict = {}
    rechecks: list = []
    queue: dict = {}
    routed: list = []
    pipeline_now: list = []
    changes: list = []
    recs: dict = {}
    paths: list = []


class SweepFlow(Flow[SweepState]):

    @start()
    def collect(self):
        """Steps 1 to 4, no model."""
        self.state.front = pipeline.front_half(self.state.live, FRAMEWORK)
        self.state.estimate = pipeline.estimate_for(self.state.front, config.MODEL, overhead=2.5)  # agents talk more
        DATA["front"] = self.state.front
        DATA["recheck_tools"] = make_recheck_tools(pipeline.all_rows(self.state.front), self.state.front["inbox"])

    @router(collect)
    def cost_gate(self):
        """Step 5: a router returns a label; @listen("approved") and @listen("declined") pick it up."""
        self.state.approved = cli.approve(self.state.estimate, FRAMEWORK, self.state.yes)
        return "approved" if self.state.approved else "declined"

    @listen("approved")
    def intake(self):
        """Steps 6 and 7: inbox clerk and recheck scout, in parallel."""
        out = intake_crew().kickoff(inputs={
            "mails": prompts.render_mails(self.state.front["inbox"]),
            "rechecks": prompts.render_rechecks(self.state.front["last"].get("rechecks", []))})
        self.state.inbox = out.tasks_output[0].pydantic.model_dump()
        self.state.rechecks = [r.model_dump() for r in out.tasks_output[1].pydantic.results]

    @listen(intake)
    def screen(self):
        """Steps 8 to 10: build the queue, one screening crew run per posting, then route."""
        alert_ids = [i for m in self.state.inbox["items"] for i in m["alert_job_ids"]]
        self.state.queue = pipeline.build_queue(self.state.front, alert_ids)
        todo = self.state.queue["to_read"]
        outs = screening_crew().kickoff_for_each(
            inputs=[{"job_id": p["id"], "posting": prompts.render_posting(p)} for p in todo])
        reports = [{**o.pydantic.model_dump(), "job_id": p["id"]} for p, o in zip(todo, outs) if o.pydantic]
        self.state.routed = report.route_all(todo, reports)   # step 10, code decides
        self.state.pipeline_now, self.state.changes = pipeline.update_pipeline(
            self.state.front["last"].get("pipeline", []), self.state.inbox["items"])

    @listen(screen)
    def lead(self):
        """Step 11: the sweep lead's recommendations."""
        text = prompts.render_synthesis_input(self.state.routed, self.state.changes, self.state.rechecks,
                                              self.state.front["cut"])
        self.state.recs = lead_crew().kickoff(inputs={"sweep_input": text}).pydantic.model_dump()

    @listen(or_(lead, "declined"))
    def write(self):
        """Steps 12 and 13, no model. Reached from the lead, or straight from a declined cost gate."""
        s = self.state
        sweep = report.assemble(FRAMEWORK, config.MODEL, s.front, s.estimate, s.approved, s.queue or None, s.routed,
                                s.pipeline_now or None, s.changes, s.rechecks, s.recs or None)
        s.paths = [str(p) for p in report.finish(sweep)]
        return s.paths


if __name__ == "__main__":
    args = cli.parse(FRAMEWORK)
    flow = SweepFlow()
    flow.kickoff(inputs={"live": args.live, "yes": args.yes})
    for p in flow.state.paths:
        print("wrote", p)
