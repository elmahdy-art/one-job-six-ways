# The n8n version

The same 13 steps, drawn as a workflow you can watch run. The steps that need no AI run in `step_server.py`, a small local service over the shared code in `common/`, so the rules and the reports match the other versions. The AI steps are n8n's own nodes.

| Steps | n8n node |
|---|---|
| 1 to 4 | **1-4 Collect (no model)**, an HTTP request to the local service |
| 5 | **5 Cost gate**, a form page that shows the estimate and waits for an answer |
| 6 | **6 Read the inbox**, a Basic LLM Chain |
| 7 | **7 Recheck agent**, an AI Agent with two HTTP Request tools |
| 8 | **8 Queue (no model)** |
| 9 | **One item per posting**, then **9 Gate check** runs once for each |
| 10 | **Pair each verdict with its posting**, **Collect the verdicts**, **10 Route (no model)** |
| 11 | **11 Sweep lead**, a Basic LLM Chain |
| 12, 13 | **12-13 Write the reports (no model)** |

## What is different here

- Steps 6 and 7 start from the same node, but n8n runs them one after the other. The LangChain, LangGraph, CrewAI and AutoGen versions run them at the same time.
- Every node runs once per item, so step 9 needs no loop.
- n8n's AI nodes are LangChain underneath. Its Claude node already leaves out `temperature`.

## Run it

Set up the project first, as in the [main README](../README.md#try-it). Then start three things:

```
uv run 06_n8n/step_server.py
uv run 06_n8n/mock_server.py
npx n8n
```

Each one needs its own terminal. On Windows, `pwsh -File 06_n8n/start-n8n.ps1` starts all three.

Now put the workflow into n8n, one of two ways.

**With an API key.** In n8n, open Settings, then n8n API, and create a key. Put it in `.env` as `N8N_API_KEY` and run `uv run 06_n8n/n8n_sync.py push`. This creates the workflow and two local credentials with no real keys in them.

**By hand.** Import `job-sweep.workflow.json`. Create an Anthropic credential named `Mock Claude (free test)` with the API key `mock-key-not-real` and the base URL `http://127.0.0.1:8792`, and pick it on both Claude nodes. The local Qwen node needs an OpenAI credential named `LM Studio (local)` with the API key `lm-studio` and the base URL `http://localhost:1234/v1`. Then publish the workflow.

The sweep starts from http://localhost:5678/form/job-sweep.

## The free test

```
uv run 06_n8n/test_n8n.py
```

It runs the workflow once against the fake Claude and checks both reports against the same answer key as the other versions. Last run on n8n 2.45.3.

To use real Claude, create an Anthropic credential with your own key in n8n and pick it on the **Claude** node. The cost gate shows the estimate before anything is spent. One warning: the test address with `?test=no` skips that question, so with a real key it spends money without asking.

## Files

| File | What it is |
|---|---|
| `job-sweep.workflow.json` | the workflow |
| `step_server.py` | the steps that need no AI, on port 8765 |
| `mock_server.py` | the fake Claude, on port 8792 |
| `n8n_sync.py` | sends the file to n8n, or pulls n8n's version back into the file |
| `mock-credentials.json` | the two local credentials, with placeholder keys |
| `start-n8n.ps1` | starts everything on Windows |
| `test_n8n.py` | the free test |
