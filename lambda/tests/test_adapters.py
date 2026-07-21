"""Unit tests for the metric adapters.

Redis/BullMQ use fakeredis; HTTP/Victoria Metrics use the `responses` library;
SQS/CloudWatch monkeypatch the module-level boto3 client; command runs real
subprocesses. None of these hit the network.
"""

import fakeredis
import pytest
import requests
import responses
from adapters import (
    _redis_client,
    bullmq_adapter,
    cloudwatch_adapter,
    command_adapter,
    http_adapter,
    redis_adapter,
    sqs_adapter,
    victoria_metrics_adapter,
)

# --- redis ------------------------------------------------------------------

@pytest.fixture
def fake_redis(monkeypatch):
    """Point both redis-backed adapters at an in-memory fake."""
    client = fakeredis.FakeStrictRedis(decode_responses=True)
    monkeypatch.setattr(redis_adapter, "get_client", lambda url: client)
    monkeypatch.setattr(bullmq_adapter, "get_client", lambda url: client)
    return client


def test_redis_llen_sums_multiple_keys(fake_redis):
    fake_redis.rpush("a", 1, 2, 3)
    fake_redis.rpush("b", 1, 2)
    out = redis_adapter.read_metric({"url": "redis://x", "keys": ["a", "b"], "command": "LLEN"})
    assert out == 5.0


def test_redis_get_returns_float(fake_redis):
    # Regression: GET must not raise on a string reply (decode_responses).
    fake_redis.set("counter", "42")
    out = redis_adapter.read_metric({"url": "redis://x", "key": "counter", "command": "GET"})
    assert out == 42.0


def test_redis_get_missing_key_is_zero(fake_redis):
    out = redis_adapter.read_metric({"url": "redis://x", "key": "nope", "command": "GET"})
    assert out == 0.0


def test_redis_auto_dispatches_by_type(fake_redis):
    fake_redis.rpush("list_key", 1, 2, 3)      # llen -> 3
    fake_redis.sadd("set_key", "a", "b")        # scard -> 2
    fake_redis.set("str_key", "5")              # get -> 5
    out = redis_adapter.read_metric(
        {"url": "redis://x", "keys": ["list_key", "set_key", "str_key"], "command": "AUTO"}
    )
    assert out == 10.0


def test_redis_auto_skips_missing_keys(fake_redis):
    fake_redis.rpush("present", 1)
    out = redis_adapter.read_metric(
        {"url": "redis://x", "keys": ["present", "absent"], "command": "AUTO"}
    )
    assert out == 1.0


def test_redis_unsupported_command(fake_redis):
    with pytest.raises(ValueError, match="Unsupported Redis command"):
        redis_adapter.read_metric({"url": "redis://x", "key": "a", "command": "DBSIZE"})


def test_redis_requires_key_or_keys(fake_redis):
    with pytest.raises(ValueError, match="either 'key' or 'keys'"):
        redis_adapter.read_metric({"url": "redis://x", "command": "LLEN"})


def test_redis_client_enables_decode_responses(monkeypatch):
    captured = {}

    class _FakeClient:
        def close(self):
            pass

    def fake_from_url(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return _FakeClient()

    monkeypatch.setattr(_redis_client.redis_lib, "from_url", fake_from_url)
    _redis_client._client = None
    _redis_client._client_url = None
    _redis_client.get_client("redis://host")
    assert captured["kwargs"]["decode_responses"] is True


def test_redis_client_reconnects_on_url_change(monkeypatch):
    created = []

    class _FakeClient:
        def __init__(self, url):
            self.url = url
            self.closed = False

        def close(self):
            self.closed = True

    def fake_from_url(url, **kwargs):
        c = _FakeClient(url)
        created.append(c)
        return c

    monkeypatch.setattr(_redis_client.redis_lib, "from_url", fake_from_url)
    _redis_client._client = None
    _redis_client._client_url = None

    a = _redis_client.get_client("redis://one")
    a2 = _redis_client.get_client("redis://one")
    assert a is a2  # cached
    b = _redis_client.get_client("redis://two")
    assert b is not a
    assert a.closed is True  # old client closed on url change


# --- bullmq -----------------------------------------------------------------

def test_bullmq_default_include_sums_wait_active_delayed(fake_redis):
    fake_redis.rpush("bull:jobs:wait", 1, 2, 3)     # llen 3
    fake_redis.rpush("bull:jobs:active", 1)          # llen 1
    fake_redis.zadd("bull:jobs:delayed", {"x": 1, "y": 2})  # zcard 2
    fake_redis.zadd("bull:jobs:completed", {"z": 1})  # not counted by default
    out = bullmq_adapter.read_metric({"url": "redis://x", "queue_name": "jobs"})
    assert out == 6.0


def test_bullmq_custom_prefix_and_include(fake_redis):
    fake_redis.rpush("myq:jobs:wait", 1, 2)
    out = bullmq_adapter.read_metric(
        {"url": "redis://x", "queue_name": "jobs", "prefix": "myq", "include": ["wait"]}
    )
    assert out == 2.0


def test_bullmq_unknown_state(fake_redis):
    with pytest.raises(ValueError, match="Unknown BullMQ state"):
        bullmq_adapter.read_metric(
            {"url": "redis://x", "queue_name": "jobs", "include": ["bogus"]}
        )


# --- http -------------------------------------------------------------------

def test_http_extract_value_dict_path():
    assert http_adapter._extract_value({"data": {"count": 7}}, ".data.count") == 7


def test_http_extract_value_list_index():
    assert http_adapter._extract_value({"items": [10, 20, 30]}, ".items.1") == 20


def test_http_extract_value_cannot_traverse_scalar():
    with pytest.raises(ValueError, match="Cannot traverse"):
        http_adapter._extract_value({"n": 5}, ".n.deeper")


@responses.activate
def test_http_read_metric_default_path():
    responses.add(responses.GET, "https://api.test/metric", json={"value": 12.5}, status=200)
    out = http_adapter.read_metric({"url": "https://api.test/metric"})
    assert out == 12.5


@responses.activate
def test_http_read_metric_custom_path_and_headers():
    responses.add(responses.GET, "https://api.test/m", json={"data": {"n": 3}}, status=200)
    out = http_adapter.read_metric(
        {"url": "https://api.test/m", "json_path": ".data.n", "headers": {"X-Auth": "t"}}
    )
    assert out == 3.0


@responses.activate
def test_http_read_metric_raises_on_http_error():
    responses.add(responses.GET, "https://api.test/bad", status=500)
    with pytest.raises(requests.HTTPError):
        http_adapter.read_metric({"url": "https://api.test/bad"})


# --- victoria metrics -------------------------------------------------------

@responses.activate
def test_vm_appends_query_path_and_sums_vector():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={
            "status": "success",
            "data": {
                "resultType": "vector",
                "result": [
                    {"value": [0, "2"]},
                    {"value": [0, "3.5"]},
                ],
            },
        },
        status=200,
    )
    out = victoria_metrics_adapter.read_metric({"url": "https://vm.test", "query": "up"})
    assert out == 5.5


@responses.activate
def test_vm_scalar_result():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={"status": "success", "data": {"resultType": "scalar", "result": [0, "9"]}},
        status=200,
    )
    out = victoria_metrics_adapter.read_metric({"url": "https://vm.test/api/v1/query", "query": "x"})
    assert out == 9.0


@responses.activate
def test_vm_matrix_uses_last_value():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={
            "status": "success",
            "data": {"resultType": "matrix", "result": [{"values": [[0, "1"], [1, "4"]]}]},
        },
        status=200,
    )
    out = victoria_metrics_adapter.read_metric({"url": "https://vm.test", "query": "x"})
    assert out == 4.0


@responses.activate
def test_vm_query_failure_status():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={"status": "error", "error": "bad query"},
        status=200,
    )
    with pytest.raises(RuntimeError, match="query failed"):
        victoria_metrics_adapter.read_metric({"url": "https://vm.test", "query": "x"})


@responses.activate
def test_vm_empty_vector():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={"status": "success", "data": {"resultType": "vector", "result": []}},
        status=200,
    )
    with pytest.raises(ValueError, match="no samples"):
        victoria_metrics_adapter.read_metric({"url": "https://vm.test", "query": "x"})


@responses.activate
def test_vm_unsupported_result_type():
    responses.add(
        responses.GET,
        "https://vm.test/api/v1/query",
        json={"status": "success", "data": {"resultType": "string", "result": [0, "x"]}},
        status=200,
    )
    with pytest.raises(ValueError, match="Unsupported"):
        victoria_metrics_adapter.read_metric({"url": "https://vm.test", "query": "x"})


# --- sqs --------------------------------------------------------------------

class _FakeSqs:
    def __init__(self, attrs):
        self._attrs = attrs
        self.last_kwargs = None

    def get_queue_attributes(self, **kwargs):
        self.last_kwargs = kwargs
        return {"Attributes": self._attrs}


def test_sqs_visible_only(monkeypatch):
    fake = _FakeSqs({"ApproximateNumberOfMessages": "7"})
    monkeypatch.setattr(sqs_adapter, "sqs", fake)
    out = sqs_adapter.read_metric({"queue_url": "https://sqs.us-east-1.amazonaws.com/1/q"})
    assert out == 7.0
    assert fake.last_kwargs["AttributeNames"] == ["ApproximateNumberOfMessages"]


def test_sqs_includes_in_flight(monkeypatch):
    fake = _FakeSqs(
        {"ApproximateNumberOfMessages": "7", "ApproximateNumberOfMessagesNotVisible": "3"}
    )
    monkeypatch.setattr(sqs_adapter, "sqs", fake)
    out = sqs_adapter.read_metric(
        {"queue_url": "https://sqs.us-east-1.amazonaws.com/1/q", "include_in_flight": True}
    )
    assert out == 10.0


# --- cloudwatch -------------------------------------------------------------

class _FakeCloudWatch:
    def __init__(self, datapoints):
        self._datapoints = datapoints

    def get_metric_statistics(self, **kwargs):
        return {"Datapoints": self._datapoints}


def test_cloudwatch_returns_latest_datapoint(monkeypatch):
    import datetime as _dt

    dps = [
        {"Timestamp": _dt.datetime(2026, 1, 1, 12, 0), "Average": 10.0},
        {"Timestamp": _dt.datetime(2026, 1, 1, 12, 1), "Average": 20.0},
    ]
    monkeypatch.setattr(cloudwatch_adapter, "cloudwatch", _FakeCloudWatch(dps))
    out = cloudwatch_adapter.read_metric(
        {"namespace": "AWS/ECS", "metric_name": "CPUUtilization", "statistic": "Average"}
    )
    assert out == 20.0


def test_cloudwatch_no_datapoints_raises(monkeypatch):
    monkeypatch.setattr(cloudwatch_adapter, "cloudwatch", _FakeCloudWatch([]))
    with pytest.raises(ValueError, match="No datapoints"):
        cloudwatch_adapter.read_metric({"namespace": "N", "metric_name": "M"})


# --- command ----------------------------------------------------------------

def test_command_returns_float():
    assert command_adapter.read_metric({"script": "echo 42"}) == 42.0


def test_command_nonzero_exit():
    with pytest.raises(RuntimeError, match="exited with code"):
        command_adapter.read_metric({"script": "exit 3"})


def test_command_empty_output():
    with pytest.raises(ValueError, match="no output"):
        command_adapter.read_metric({"script": "true"})


def test_command_non_numeric_output():
    with pytest.raises(ValueError):
        command_adapter.read_metric({"script": "echo hello"})
