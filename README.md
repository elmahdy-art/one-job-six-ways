# One job, six ways

Five AI frameworks sorted the same nine job postings into the same lists. In one test with scripted replies, **CrewAI sent 64% more text to the model than LangChain**.

The sixth version uses plain Python. It shows how far a search can get before the first model call.

**[Read the sample report](docs/sample-report.md)** · [See the answer key](#the-answer-key) · [View the app](docs/web-page.png)

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/comparison-dark.png">
  <img src="docs/comparison-light.png" alt="Bar chart: characters sent to the model in one free test run. n8n 62 thousand, LangChain 65 thousand, LangGraph 65 thousand, AutoGen 73 thousand, CrewAI 107 thousand.">
</picture>
</p>

LangChain sent 65,085 characters and CrewAI sent 106,526, both in 13 calls. CrewAI adds instructions and a longer copy of the output format to each task. The count measures text sent in this exercise. Cost, speed and the quality of a real model's judgment are separate questions.

## The same search in six versions

Each AI version reads job postings and a mailbox, checks each posting against a candidate's rules and writes a shortlist. The candidate decides where to apply. No version sends an application.

[LangChain](01_langchain/sweep_chain.py) · [LangGraph](02_langgraph/sweep_graph.py) · [CrewAI](03_crewai/sweep_crew.py) · [AutoGen](04_autogen/sweep_team.py) · [n8n](06_n8n/README.md) · [Plain Python](00_no_model/sweep_no_model.py)

The candidate, Sam Rivera, is invented, and so are the employers and Sam's rules: publication and brand work, in or near DC or remote, full time from $80,000 a year, little travel, and no clearance check to wait for.

## Try it

You need [uv](https://docs.astral.sh/uv/). There is no API key to set up and nothing to pay.

```
git clone https://github.com/elmahdy-art/one-job-six-ways
cd one-job-six-ways
uv venv --python 3.13
uv pip install -r requirements.txt
uv run tests/test_all.py
```

The test starts a simulated reader on your computer and checks the reports against the [answer key](#the-answer-key). Run `uv run tests/test_n8n_consent.py` to check the exported workflow and approval rules offline. The [full n8n test](06_n8n/README.md#the-free-test) needs n8n running.

There is also a web page over the LangGraph version:

```
uv run tests/demo_app.py
```

Open http://localhost:8501, press **Run sweep**, then **Approve and run**.

![The web page after a run: three jobs to act on now, two on the bridge list, ten set aside, and a card for each job with the reason and the next step](docs/web-page.png)

## What the test does and doesn't show

The fake Claude's replies are scripted. The test shows that each version asks for the right things, follows the rules and writes the right report. It can't show how well a real model judges a posting.

## On a real model

So I ran the LangChain version on Qwen3.8 27B, on my own PC, with nothing scripted. I ran it twice and got the same score both times. The runs took 13 and 10 minutes and cost nothing.

| What was marked | Score |
|---|---|
| Postings on the right list | 9 of 9 |
| Discards for the right reason | 4 of 4 |
| Pay read correctly | 9 of 9 |
| Quotes that really are in the posting | 30 of 30, then 31 of 31 |
| Mail sorted correctly | 4 of 4 |
| Open jobs rechecked correctly | 4 of 4 |

It is a small test, and the postings and the rules were written together. It shows the whole thing works on a real model. It doesn't show that Qwen reads every posting right. The other versions haven't had a real run yet.

You can read [the report it wrote](docs/sample-report.md), unedited. [`tests/score.py`](tests/score.py) does the marking. To mark a run of your own, give it the `results` file that lands next to the reports.

## How it works

| Step | What happens | Who does it |
|---|---|---|
| 1 | Load what the last run saw | code |
| 2 | Read the job boards | code |
| 3 | Filter by title, drop what was already seen, sort into buckets | code |
| 4 | Read the mailbox and the Indeed cards | code |
| 5 | Show the estimate and ask for approval in interactive runs | you |
| 6 | Sort the mail: rejection, interview, job alert, receipt | model |
| 7 | Check the jobs left open last time | model, with two tools |
| 8 | Build the queue and drop duplicates | code |
| 9 | Read each posting and judge five rules, quoting the text | model, once per posting |
| 10 | Route it: main list, bridge list or discard | code |
| 11 | Write the recommendations | model |
| 12 | Write the two reports | code |
| 13 | Save the state for next time | code |

The model judges and has to quote the posting. Code makes the decision in step 10, so the same judgements always give the same list. The bridge list is for contract, part time and hourly work.

## How each framework does it

| | LangChain | LangGraph | CrewAI | AutoGen |
|---|---|---|---|---|
| The whole run | one LCEL chain | a `StateGraph` | a `Flow` with three crews | an async `main()` |
| Waiting for the yes | `RunnableBranch` after `input()` | `interrupt()` and a checkpointer | a `@router` step | `input()` |
| Steps 6 and 7 together | `RunnablePassthrough.assign` | two nodes, then a join | `async_execution=True` | `asyncio.gather` |
| Tools in step 7 | `@tool` and `create_agent` | the same agent inside a node | an `Agent` with `tools` | functions passed to an `AssistantAgent` |
| One check per posting | `.batch()` | `Send` per posting | `kickoff_for_each` | one agent per posting |
| Structured output | `PydanticOutputParser` | the same chain inside a node | `output_pydantic` | the schema in the prompt |
| Recommendations | one chain | one node | a sweep lead agent | a lead and a skeptic who checks the lead against the postings |

Each file starts with a note on what it shows. The n8n version is explained in [its own README](06_n8n/README.md).

## Where each one tripped

Claude Opus 5.5 is stricter than older models about a few settings, and the frameworks still send some of them. The fake Claude refuses them all, so the test catches it.

- **LangChain 1.4:** `with_structured_output()` forces a tool call, which the model refuses. The chains use `PydanticOutputParser`.
- **CrewAI 1.15:** an agent with exactly one tool is forced to use it. Here an agent has either no tools or two.
- **AutoGen 0.7.5:** it puts `temperature=1.0` on every request. The API version these packages use still accepts that one value, and the newer version (2026-10-21) accepts none, so `make_client()` takes it out.
- **CrewAI and AutoGen** leave out the model's thinking when they send tool results back, and Anthropic's docs ask for it to come back unchanged. The fake Claude only counts this. I don't know yet whether the real API accepts it.

## The answer key

<details>
<summary>Where every posting should end up, and why</summary>

| Posting | Goes to | Why |
|---|---|---|
| Harbor Policy Institute, Publications Designer | main | reports and templates, hybrid in DC, $82,000 to $96,000 |
| Ledgerline Health, Senior Brand Designer | main | the card says New York, the posting says fully remote, and the posting wins |
| Riverbend Press, Publication Designer | main | only arrives through a job alert mail |
| Northgate Creative Staffing, Production Artist | bridge | a six month contract at an hourly rate |
| Pagewell Learning, Print & Layout Specialist | bridge | part time, and only the Indeed card can be read |
| Tidewater Analytics, Graphic Designer | discard: clearance | works for a federal client and never says that no clearance is needed |
| Meridian Analytics Group, Senior Graphic Designer | discard: travel | two weeks of travel every month |
| Brightfield University, Visual Communications Specialist | discard: craft | the title sounds right, the work is photography and video |
| Quillmark Tutoring, Graphic Design Tutor | discard: craft | teaching |
| Summit Civic Media, Senior Graphic Designer | dropped before the model | "Public Trust" is written in the posting |
| Crestview and Kestrel | dropped before the model | federal contractors |
| Orbit Apps | dropped before the model | product design |
| Atlas Mutual and Lumen Studio | dropped before the model | on site and too far away |
| Ledgerline on Indeed | duplicate | the same job as the one above |
| Mail from Northfield Bank | interview | moves that application to the interview stage |
| Mail from Bluepeak and Lakeshore | rejection, receipt | |
| "Complete your application" from Indeed | other | an unfinished form, so not a sent application |

</details>

## Use it for your own search

**Before adding a paid key**, check which run you are starting. The interactive Python commands and the n8n form ask for approval. The Python option `--yes` gives that approval in advance. The n8n test runs automatically with fictional data and the local mock reader. Keep paid credentials off the mock node. If you imported an older version, replace it with the [current workflow](06_n8n/README.md#run-it) before testing.

1. Put your details in [`common/config.py`](common/config.py) and the companies you follow in [`common/sources.py`](common/sources.py).
2. Copy `.env.example` to `.env` and add your API key.
3. Run a version with `--live`, for example `uv run 02_langgraph/sweep_graph.py --live`.

For the invented postings, the estimate with Claude Opus 5.5 ranged from $0.68 to $1.71 depending on the version. The estimate is deliberately conservative.

Live runs read the public job board APIs of Greenhouse, Lever, Ashby and Workable. LinkedIn's terms don't allow automated reading, so the project doesn't touch it. Mail and Indeed cards come from two JSON files you fill in yourself, `my_data/inbox.json` and `my_data/indeed.json`. One gap: in live runs, job alert mails are sorted but the jobs inside them aren't screened.

## My role

I'm [Mohamed Elmahdy](https://elmahdy.art), a graphic designer in Washington, DC. I used a search for publication and brand design work to compare the frameworks. I checked the shortlists against an answer key. A separate script checks whether each quote appears in the posting. Claude Code wrote most of the code. Codex reran the scripted Python tests and helped present the results.

## License

The [MIT License](LICENSE) covers the code in this repository. It excludes fonts and artwork, including illustrations, screenshots and graphics. Third party materials retain their own licenses.
