"""Send the workflow file to your running n8n, or fetch your n8n edits back into the file, through n8n's API.

Use it to keep job-sweep.workflow.json and your n8n in step. If you edit the workflow in n8n's editor, pull
first, so a push never overwrites your changes.

Needs these lines in the project's .env or in 06_n8n\\.env (you write them; nothing here prints the key):
    N8N_API_KEY=<the key you created in n8n under Settings, n8n API>
    N8N_URL=http://localhost:5678          (optional, this is the default)

    python 06_n8n\\n8n_sync.py push     # file -> n8n (creates or updates, then publishes)
    python 06_n8n\\n8n_sync.py pull     # n8n -> file
    python 06_n8n\\n8n_sync.py status   # is the key accepted, and is the workflow there?

A push keeps the credential you picked on each node in n8n (your own Anthropic key on the Claude node, say):
it only fills in a credential where the node has none. The two local credentials it may create, Mock Claude
and LM Studio, hold no secrets (mock-credentials.json).
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import config  # noqa: E402  (loads the project's .env into the environment)

HERE = Path(__file__).resolve().parent
config._load_env(HERE / ".env")   # a .env next to this file works too; the project's .env wins when both set a key
FILE = HERE / "job-sweep.workflow.json"
CREDS = HERE / "mock-credentials.json"
URL = os.getenv("N8N_URL", "http://localhost:5678").rstrip("/")
KEY = os.getenv("N8N_API_KEY", "")
WORKFLOW_FIELDS = ("name", "nodes", "connections", "settings")   # what the API accepts on create and update


def api(method: str, path: str, body=None):
    req = urllib.request.Request(f"{URL}/api/v1{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-N8N-API-KEY": KEY, "accept": "application/json",
                                          "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code == 401:
            sys.exit("n8n refused the API key (401). Check N8N_API_KEY in .env, or create a new key in n8n.")
        sys.exit(f"n8n answered {e.code} to {method} {path}: {detail}")
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach n8n at {URL} ({e.reason}). Is it running?")


def all_pages(path: str) -> list:
    out, cursor = [], None
    while True:
        sep = "&" if "?" in path else "?"
        page = api("GET", path + (f"{sep}cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        out += page.get("data", [])
        cursor = page.get("nextCursor")
        if not cursor:
            return out


def find_workflow(name: str) -> dict | None:
    hits = [w for w in all_pages(f"/workflows?name={urllib.parse.quote(name)}&limit=100") if w["name"] == name]
    return hits[0] if hits else None


def ensure_credentials() -> dict:
    """Name -> id of the two local credentials in n8n, created when missing."""
    have = {c["name"]: c["id"] for c in all_pages("/credentials?limit=100")}
    for c in json.loads(CREDS.read_text(encoding="utf-8")):
        if c["name"] not in have:
            have[c["name"]] = api("POST", "/credentials", {"name": c["name"], "type": c["type"], "data": c["data"]})["id"]
            print(f"created credential: {c['name']}")
    return have


def push() -> None:
    wf = json.loads(FILE.read_text(encoding="utf-8"))
    cred_ids = ensure_credentials()
    live = find_workflow(wf["name"])
    live_nodes = {n["name"]: n for n in api("GET", f"/workflows/{live['id']}")["nodes"]} if live else {}
    # Never carry a production credential over to the automatic test branch.
    mock_node = "Mock Claude (free tests)"
    mock_name = "Mock Claude (free test)"
    mock_id = cred_ids.get(mock_name)
    previous = live_nodes.get(mock_node, {}).get("credentials") or {}
    if not mock_id or (previous and previous.get("anthropicApi", {}).get("id") != mock_id):
        sys.exit("Check the local mock credential on the test node before syncing. The workflow was not published.")
    if not any(n["name"] == mock_node for n in wf["nodes"]):
        sys.exit("The test node is missing. Import the current workflow before syncing.")
    for node in wf["nodes"]:
        if node["name"] == mock_node:
            node["credentials"] = {"anthropicApi": {"id": mock_id, "name": mock_name}}
            continue
        kept = live_nodes.get(node["name"], {}).get("credentials")
        if kept:
            node["credentials"] = kept          # your choice in n8n wins over the file
        elif node.get("credentials"):
            for ref in node["credentials"].values():
                ref["id"] = cred_ids.get(ref["name"], ref["id"])
    body = {k: wf[k] for k in WORKFLOW_FIELDS}
    if live:
        api("PUT", f"/workflows/{live['id']}", body)
        wid = live["id"]
        print(f"updated workflow {wf['name']!r} ({wid})")
    else:
        wid = api("POST", "/workflows", body)["id"]
        print(f"created workflow {wf['name']!r} ({wid})")
    api("POST", f"/workflows/{wid}/activate")
    print(f"published. Form: {URL}/form/job-sweep   Editor: {URL}/workflow/{wid}")


def pull() -> None:
    name = json.loads(FILE.read_text(encoding="utf-8"))["name"]
    live = find_workflow(name)
    if not live:
        sys.exit(f"No workflow named {name!r} in n8n yet: push first.")
    wf = api("GET", f"/workflows/{live['id']}")
    keep = {k: wf[k] for k in WORKFLOW_FIELDS}
    out = {"id": wf["id"], "name": wf["name"], "active": False, "settings": keep["settings"], "pinData": {}, "tags": [],
           "nodes": keep["nodes"], "connections": keep["connections"]}
    FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"pulled {name!r} ({wf['id']}) into {FILE.relative_to(ROOT).as_posix()}")


def status() -> None:
    name = json.loads(FILE.read_text(encoding="utf-8"))["name"]
    live = find_workflow(name)
    print(f"n8n at {URL} accepted the key.")
    print(f"workflow {name!r}: " + (f"present ({live['id']}, published: {live.get('active')})" if live else "not there yet"))


if __name__ == "__main__":
    if not KEY:
        sys.exit("No N8N_API_KEY in .env yet. Create one in n8n (Settings, n8n API) and add the line to .env.")
    {"push": push, "pull": pull, "status": status}.get((sys.argv[1:] or ["status"])[0], status)()
