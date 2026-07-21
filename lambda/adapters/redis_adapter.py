from ._redis_client import get_client

SUPPORTED_COMMANDS = {"LLEN", "GET", "ZCARD", "SCARD", "HLEN", "AUTO"}

TYPE_TO_COMMAND = {
    "list": "llen",
    "zset": "zcard",
    "set": "scard",
    "hash": "hlen",
    "string": "get",
}


def read_metric(config):
    """Read a numeric metric from Redis.

    Config keys:
        url: Redis connection URL
        key: single Redis key to query
        keys: list of Redis keys to query (results are summed)
        command: Redis command (LLEN, GET, ZCARD, SCARD, HLEN, AUTO)
    """
    command = config.get("command", "LLEN").upper()
    if command not in SUPPORTED_COMMANDS:
        raise ValueError(f"Unsupported Redis command: {command}. Supported: {SUPPORTED_COMMANDS}")

    client = get_client(config["url"])

    if config.get("keys") is not None:
        keys = config["keys"]
    elif config.get("key") is not None:
        keys = [config["key"]]
    else:
        raise ValueError("Redis source requires either 'key' or 'keys'")

    if command == "AUTO":
        total = 0.0
        for k in keys:
            key_type = client.type(k)
            cmd_name = TYPE_TO_COMMAND.get(key_type)
            if cmd_name is None:
                if key_type == "none":
                    continue
                raise ValueError(f"Unsupported Redis type '{key_type}' for key '{k}'")
            total += _to_float(getattr(client, cmd_name)(k))
        return total

    cmd_fn = getattr(client, command.lower())
    return sum(_to_float(cmd_fn(k)) for k in keys)


def _to_float(value):
    """Coerce a Redis reply to float, treating a missing key (None) as 0."""
    if value is None:
        return 0.0
    return float(value)
