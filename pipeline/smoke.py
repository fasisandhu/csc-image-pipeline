"""Step 2 smoke test: one call per adapter path, stop on first failure.

    python -m pipeline.smoke            # cloudflare text, cloudflare with ref, gemini standard 1K with ref
    python -m pipeline.smoke cloudflare # free calls only
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import ledger
from .generate import run
from .providers import ProviderError

_PROMPTS = json.loads(Path(__file__).with_name("smoke_prompts.json").read_text(encoding="utf-8"))  # fixed text
DRAFT_PROMPT = _PROMPTS["DRAFT_PROMPT"]
REF_PROMPT = _PROMPTS["REF_PROMPT"]
FINAL_PROMPT = _PROMPTS["FINAL_PROMPT"]


def main(which: str = "all") -> int:
    load_dotenv(ledger.ROOT / ".env")
    print("Before:", ledger.status())
    try:
        draft, r = run("draft", DRAFT_PROMPT, tag="smoke-cf-text")
        print(f"OK  cloudflare text   {draft.name}  {r.width}x{r.height}  ~{r.units['neurons']} neurons")
        draft2, r = run("draft", REF_PROMPT, refs=[draft], tag="smoke-cf-ref")
        print(f"OK  cloudflare ref    {draft2.name}  {r.width}x{r.height}  ~{r.units['neurons']} neurons")
        if which == "all":
            final, r = run("standard", FINAL_PROMPT, refs=[draft], size="1K", tag="smoke-nb2")
            print(f"OK  gemini standard   {final.name}  {r.width}x{r.height}  ${r.cost_usd:.4f} ({r.cost_basis}) {r.units}")
    except (ProviderError, ledger.BudgetError) as e:
        print(f"FAIL {e}")
        return 1
    finally:
        print("After: ", ledger.status())
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
