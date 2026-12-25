"""The two tools the recheck agent calls, plus a parser for frameworks that return plain text.

Each framework wraps these same functions in its own tool type (LangChain @tool, CrewAI @tool,
AutoGen plain functions), so the tool behaviour is identical everywhere."""
import json
import re


def make_recheck_tools(rows: list[dict], mails: list[dict]):
    """Build the tools over this sweep's data. Closures keep the data out of the model's arguments."""

    def is_still_posted(query: str) -> str:
        """Search every job row this sweep saw (all boards, older rows included, both Indeed feeds and the
        alert postings) for an employer or job title. Returns the matching rows, or NOT FOUND."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        hits = [r for r in rows if words and all(w in f"{r['employer']} {r['title']}".lower() for w in words)]
        if not hits:
            return f"NOT FOUND in {len(rows)} rows for: {query}"
        return "\n".join(f"FOUND {r['id']} | {r['employer']} | {r['title']} | {r['source']} | posted {r['posted']}"
                          for r in hits[:10])

    def search_inbox(query: str) -> str:
        """Search the mail received since the last sweep (sender, subject and body) for a word or name.
        Returns the matching mails with their dates and subjects, or NO MAIL."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        hits = [m for m in mails if words and all(w in f"{m['from']} {m['subject']} {m['body']}".lower() for w in words)]
        if not hits:
            return f"NO MAIL matching: {query}"
        return "\n\n".join(f"{m['date']} | from {m['from']} | {m['subject']}\n{m['body'][:400]}" for m in hits[:5])

    return is_still_posted, search_inbox


def parse_json(text: str, model_cls):
    """Pull the first JSON object out of a model's reply and validate it. Tolerates ```json fences
    and a sentence before the object."""
    if isinstance(text, list):  # some clients return content blocks
        text = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in text)
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    if start < 0:
        raise ValueError(f"no JSON object in reply: {text[:200]}")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return model_cls.model_validate(obj)
