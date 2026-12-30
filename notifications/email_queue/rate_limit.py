"""Token-bucket rate-limiter voor de email-queue.

Per scope (bv. `tenant:42`, `global`) een eigen bucket. Atomic via Redis
`WATCH/MULTI/EXEC` retry-loop - geen Lua-script (houdt fakeredis-tests
zonder extra dep mogelijk).

Default capacity = rate * 2 (1-2 seconden burst toegestaan). TTL 24u
op de Redis-key voorkomt geheugenlek bij verlaten tenants.
"""

from __future__ import annotations

import time
from typing import Any, cast

import redis

from notifications.email_queue._redis import get_redis

_BUCKET_TTL_SEC = 86400  # 24u
_BUCKET_PREFIX = "emqueue:ratelimit:"


def acquire(scope: str, refill_per_sec: float) -> tuple[bool, float]:
    """Probeer 1 token uit de bucket te claimen.

    Args:
        scope: unieke sleutel-naam, bv. "tenant:42" of "global".
        refill_per_sec: refill-rate in tokens per seconde. Capacity (burst-
            grootte) wordt automatisch op `refill_per_sec * 2` gezet.

    Returns:
        (True, 0.0) als token verkregen.
        (False, wait_seconds) als bucket leeg; caller moet `wait_seconds` wachten
        voordat de volgende `acquire` slaagt.
    """
    capacity = refill_per_sec * 2
    key = f"{_BUCKET_PREFIX}{scope}"
    redis_client = get_redis()

    with redis_client.pipeline() as pipe:
        while True:
            try:
                pipe.watch(key)  # type: ignore[no-untyped-call]
                # redis-py's stub typt sync calls als Awaitable|list; cast naar list.
                state = cast(list[Any], pipe.hmget(key, ["tokens", "ts"]))
                now = time.time()
                tokens = float(state[0]) if state[0] is not None else capacity
                last_ts = float(state[1]) if state[1] is not None else now

                elapsed = max(0.0, now - last_ts)
                refilled = min(capacity, tokens + elapsed * refill_per_sec)

                if refilled >= 1.0:
                    new_tokens = refilled - 1.0
                    granted = True
                    wait = 0.0
                else:
                    new_tokens = refilled
                    granted = False
                    wait = (1.0 - refilled) / refill_per_sec

                pipe.multi()
                pipe.hset(key, mapping={"tokens": new_tokens, "ts": now})
                pipe.expire(key, _BUCKET_TTL_SEC)
                pipe.execute()
                return granted, wait
            except redis.WatchError:
                # Andere worker schreef tussen WATCH en EXEC - retry de hele cyclus.
                continue
