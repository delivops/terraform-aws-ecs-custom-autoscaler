from ._redis_client import get_client

# BullMQ key suffixes and their Redis types
QUEUE_KEYS = {
    "wait":    "llen",     # List
    "active":  "llen",     # List
    "paused":  "llen",     # List
    "delayed": "zcard",    # Sorted Set
    "completed": "zcard",  # Sorted Set
    "failed":  "zcard",    # Sorted Set
}


def read_metric(config):
    """Read total job count from a BullMQ queue.

    Config keys:
        url: Redis connection URL
        queue_name: BullMQ queue name (e.g. "my-jobs")
        prefix: key prefix (default: "bull")
        include: list of states to count (default: ["wait", "active", "delayed"])
    """
    client = get_client(config["url"])
    queue_name = config["queue_name"]
    prefix = config.get("prefix", "bull")
    include = config.get("include", ["wait", "active", "delayed"])

    total = 0.0
    for state in include:
        key = f"{prefix}:{queue_name}:{state}"
        cmd_name = QUEUE_KEYS.get(state)
        if cmd_name is None:
            raise ValueError(f"Unknown BullMQ state: '{state}'. Supported: {list(QUEUE_KEYS.keys())}")
        total += float(getattr(client, cmd_name)(key))
    return total
