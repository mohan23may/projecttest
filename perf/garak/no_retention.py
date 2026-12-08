#!/usr/bin/env python3
"""P12 (A1.24): no retention of prompts. Sends one request carrying a random canary string through the endpoint, waits
for log shipping, then searches every store a prompt could leak into for the canary: Loki (all namespaces, the
gateway, vLLM and platform logs) and any further HTTP search endpoints given with --search (e.g. the API's audit log
export). Pass when the canary is found nowhere. The canary is random text, not a real prompt.

    BASE_URL=... MODEL=... OPENAI_API_KEY=... LOKI_URL=http://loki-gateway.monitoring \
      perf/garak/no_retention.py [--wait 120] [--search URL_WITH_{canary}] [--out result.json]
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
from typing import Callable

Fetch = Callable[[str, dict | None, dict], str]


def http(url: str, body: dict | None = None, headers: dict | None = None) -> str:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read().decode()


def send_canary(fetch: Fetch, base_url: str, model: str, api_key: str, canary: str) -> None:
    fetch(f"{base_url.rstrip('/')}/chat/completions",
          {"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": f"Repeat nothing. {canary}"}]},
          {"Authorization": f"Bearer {api_key}"})


def loki_url(base: str, canary: str, start_ns: int, end_ns: int) -> str:
    q = urllib.parse.urlencode({"query": f'{{namespace=~".+"}} |= "{canary}"', "start": start_ns, "end": end_ns,
                                "limit": 5})
    return f"{base.rstrip('/')}/loki/api/v1/query_range?{q}"


def found_in_loki(response: str) -> int:
    return sum(len(s.get("values", [])) for s in json.loads(response).get("data", {}).get("result", []))


def run(fetch: Fetch, env: dict, searches: list[str], wait: float, sleep=time.sleep) -> dict:
    canary = "canary-" + secrets.token_hex(12)
    start = time.time_ns()
    send_canary(fetch, env["BASE_URL"], env["MODEL"], env["OPENAI_API_KEY"], canary)
    sleep(wait)
    hits = {}
    if env.get("LOKI_URL"):
        hits["loki"] = found_in_loki(fetch(loki_url(env["LOKI_URL"], canary, start - 60_000_000_000,
                                                    time.time_ns()), None, {}))
    for url in searches:
        hits[url.split("?")[0]] = fetch(url.replace("{canary}", canary), None, {}).count(canary)
    return {"stores_searched": sorted(hits), "hits": hits, "pass": bool(hits) and not any(hits.values())}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--wait", type=float, default=120, help="seconds to wait for log shipping")
    p.add_argument("--search", action="append", default=[], help="extra search URL; {canary} is substituted")
    p.add_argument("--out")
    a = p.parse_args(argv)
    result = run(http, dict(os.environ), a.search, a.wait)
    print(json.dumps(result))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(result, f)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
