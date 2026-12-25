"""Command-line flags and the cost gate, shared by every version."""
import argparse
import os
import sys

from . import config


def need_key() -> None:
    """Stop with one clear sentence instead of a long error when there is no API key."""
    name = "OPENAI_API_KEY" if config.PROVIDER == "openai" else "ANTHROPIC_API_KEY"
    if not os.getenv(name):
        sys.exit(f"No {name} found. Copy .env.example to .env and fill it in, or run the free test: uv run tests/test_all.py")


def parse(framework: str, model: bool = True) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=f"Fresh job sweep, {framework} version")
    ap.add_argument("--live", action="store_true", help="crawl the real job boards instead of the fixtures")
    ap.add_argument("--yes", action="store_true", help="approve the cost estimate without asking")
    args = ap.parse_args()
    if model:
        need_key()
    return args


def show_estimate(est: dict, framework: str) -> str:
    return (f"\nCOST GATE ({framework}, {config.MODEL}): {est['calls']} model calls, about "
            f"{est['tokens_in']:,} tokens in and {est['tokens_out']:,} out, about ${est['dollars']}"
            + ("" if est["known_price"] else " (unknown model, priced at Opus rates)") + ".")


def approve(est: dict, framework: str, auto: bool) -> bool:
    """The human gate: nothing is spent on a model until someone says yes to the estimate."""
    print(show_estimate(est, framework))
    if auto:
        print("Approved by --yes.")
        return True
    return input("Run the model steps? [y/N] ").strip().lower() in ("y", "yes")
