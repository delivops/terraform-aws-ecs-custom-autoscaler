"""Shared Redis client factory for the redis and bullmq adapters.

A single module-level client is cached and reused across warm Lambda
invocations, reconnecting only when the target URL changes. `decode_responses`
is enabled so string replies (e.g. `GET` on a counter key) come back as `str`
and convert cleanly with `float(...)` — without it, replies are `bytes` and
`float(b"5")` raises TypeError.
"""

import redis as redis_lib

_client = None
_client_url = None


def get_client(url):
    global _client, _client_url
    if _client is None or _client_url != url:
        if _client is not None:
            _client.close()
        _client = redis_lib.from_url(
            url,
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=True,
            health_check_interval=30,
            decode_responses=True,
        )
        _client_url = url
    return _client
