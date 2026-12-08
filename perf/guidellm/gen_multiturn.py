#!/usr/bin/env python3
"""P4: synthetic multi-turn traces for the cache-effectiveness test (A1.11 prefix caching).

Each conversation has a system prompt and several turns; every request resends the conversation so far, as chat
clients and agents do, so later turns share a growing prefix with earlier ones. The text is filler generated from a
fixed word list with a seed: no real prompt is used or stored. `--no-shared-prefix` writes requests with the same
token counts but nothing in common, the control run. Output is JSONL with a `prompt` column, which GuideLLM reads as
a dataset; requests are interleaved across conversations the way concurrent users arrive.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec "
         "romeo sierra tango uniform victor whiskey xray yankee zulu").split()


def filler(rng: random.Random, n_words: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(n_words))


def conversations(n: int, turns: int, system_words: int, turn_words: int, seed: int, shared: bool) -> list[list[str]]:
    rng = random.Random(seed)
    out = []
    for c in range(n):
        history = [f"[conversation {c}] " + filler(rng, system_words)]
        reqs = []
        for _ in range(turns):
            history.append(filler(rng, turn_words))
            prompt = "\n".join(history)
            if not shared:  # same length, no common prefix with any other request
                prompt = f"[{rng.random():.12f}] " + filler(rng, len(prompt.split()))
            reqs.append(prompt)
            history.append(filler(rng, turn_words))  # stands in for the assistant's previous answer
        out.append(reqs)
    return out


def interleave(convs: list[list[str]]) -> list[str]:
    """Turn t of every conversation before turn t+1 of any, so each turn finds its prefix already cached (or not)."""
    return [c[t] for t in range(max(map(len, convs), default=0)) for c in convs if t < len(c)]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--conversations", type=int, default=200)
    p.add_argument("--turns", type=int, default=6)
    p.add_argument("--system-words", type=int, default=600)
    p.add_argument("--turn-words", type=int, default=120)
    p.add_argument("--seed", type=int, default=14)
    p.add_argument("--no-shared-prefix", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    convs = conversations(a.conversations, a.turns, a.system_words, a.turn_words, a.seed, not a.no_shared_prefix)
    with a.out.open("w") as f:
        for prompt in interleave(convs):
            f.write(json.dumps({"prompt": prompt, "output_tokens_count": 128}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
