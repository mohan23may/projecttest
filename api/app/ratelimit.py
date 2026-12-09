"""Per-user and per-organisation request limits on console API routes (docs/SECURITY.md).

Token buckets held in this process: each signed-in user has a bucket of RATE_LIMIT_USER_BURST requests refilled at
RATE_LIMIT_USER_PER_MINUTE, and each organisation one of RATE_LIMIT_ORG_BURST refilled at RATE_LIMIT_ORG_PER_MINUTE.
A request takes one token from both; when either is empty the API answers 429 with Retry-After.

The repository has no Redis or Valkey, so the buckets are in-process: with N API replicas a user can make up to N
times the limit. The ingress (Envoy Gateway) carries the global per-client limit; this layer stops one user or one
tenant from starving the others on a replica. Keys are user and organisation ids; nothing else is kept.
"""
import math
import threading
import time

from fastapi import HTTPException

from . import config


class TokenBucket:
    __slots__ = ("tokens", "at")

    def __init__(self, capacity: float, now: float):
        self.tokens, self.at = capacity, now


class Limiter:
    MAX_KEYS = 100_000   # buckets kept; the least recently refilled are dropped beyond this

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def _take(self, key: str, per_minute: float, burst: float, now: float) -> float:
        """Take a token; return 0 when allowed, else the seconds until one is available. Caller holds the lock."""
        if per_minute <= 0:
            return 0.0
        capacity = max(burst, 1.0)
        b = self.buckets.get(key)
        if b is None:
            if len(self.buckets) >= self.MAX_KEYS:
                for k in sorted(self.buckets, key=lambda k: self.buckets[k].at)[: self.MAX_KEYS // 10]:
                    del self.buckets[k]
            b = self.buckets[key] = TokenBucket(capacity, now)
        rate = per_minute / 60.0
        b.tokens = min(capacity, b.tokens + (now - b.at) * rate)
        b.at = now
        if b.tokens >= 1:
            return 0.0
        return (1 - b.tokens) / rate

    def check(self, user_id: str, org_id: str) -> None:
        with self._lock:
            now = self.clock()
            wait_user = self._take(f"u:{user_id}", config.RATE_LIMIT_USER_PER_MINUTE, config.RATE_LIMIT_USER_BURST, now)
            wait_org = self._take(f"o:{org_id}", config.RATE_LIMIT_ORG_PER_MINUTE, config.RATE_LIMIT_ORG_BURST, now)
            wait = max(wait_user, wait_org)
            if wait == 0:
                for key, on in ((f"u:{user_id}", config.RATE_LIMIT_USER_PER_MINUTE), (f"o:{org_id}", config.RATE_LIMIT_ORG_PER_MINUTE)):
                    if on > 0:
                        self.buckets[key].tokens -= 1
                return
        scope = "user" if wait_user >= wait_org else "organisation"
        raise HTTPException(429, detail={"code": "rate_limited",
                                         "message": f"Too many requests for this {scope}; retry after the Retry-After seconds"},
                            headers={"Retry-After": str(max(1, math.ceil(wait)))})

    def reset(self) -> None:
        with self._lock:
            self.buckets.clear()


limiter = Limiter()
