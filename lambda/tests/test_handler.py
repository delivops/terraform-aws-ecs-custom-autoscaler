"""Tests for the Lambda I/O layer and handler() orchestration.

The AWS clients (ecs, ssm) are replaced with in-memory fakes; adapters are
swapped via the ADAPTERS registry so no source is actually contacted.
"""

import json

import handler
import pytest
import secret_resolver

# --- credential sanitization ------------------------------------------------

def test_sanitize_redacts_url_credentials():
    out = handler._sanitize("Error connecting to redis://user:s3cret@host:6379")
    assert "s3cret" not in out
    assert "user" not in out
    assert "redis://***:***@host:6379" in out


def test_sanitize_redacts_token_fields():
    out = handler._sanitize("failed with Authorization: Bearer abc.def.ghi")
    assert "abc.def.ghi" not in out
    assert "***" in out


def test_sanitize_leaves_plain_messages():
    assert handler._sanitize("No datapoints for AWS/ECS/CPUUtilization") == \
        "No datapoints for AWS/ECS/CPUUtilization"


# --- _referenced_sources ----------------------------------------------------

def test_referenced_sources_dedupes_across_policies():
    config = {
        "targets": [{"source": "q"}],
        "scale_out_rules": [{"conditions": [{"source": "q"}, {"source": "cpu"}]}],
        "scale_in_rules": [{"conditions": [{"source": "cpu"}]}],
    }
    assert handler._referenced_sources(config) == {"q", "cpu"}


# --- _policy_key ------------------------------------------------------------

def test_policy_key_uses_explicit_name():
    assert handler._policy_key({"name": "burst", "x": 1}) == "burst"


def test_policy_key_hashes_unnamed_policy():
    key = handler._policy_key({"source": "q", "per": 100})
    assert key.startswith("sha1:")
    # stable / deterministic
    assert key == handler._policy_key({"per": 100, "source": "q"})


# --- fake AWS clients -------------------------------------------------------

class _ParameterNotFound(Exception):
    pass


class _FakeSsm:
    def __init__(self, value=None):
        self.value = value
        self.put_calls = []
        self.exceptions = type("E", (), {"ParameterNotFound": _ParameterNotFound})

    def get_parameter(self, Name):
        if self.value is None:
            raise _ParameterNotFound()
        return {"Parameter": {"Value": self.value}}

    def put_parameter(self, **kwargs):
        self.put_calls.append(kwargs)


class _FakeEcs:
    def __init__(self, desired=3, running=3, exists=True):
        self.desired = desired
        self.running = running
        self.exists = exists
        self.update_calls = []

    def describe_services(self, cluster, services):
        if not self.exists:
            return {"services": []}
        return {"services": [{"desiredCount": self.desired, "runningCount": self.running}]}

    def update_service(self, cluster, service, desiredCount):
        self.update_calls.append(desiredCount)
        self.desired = desiredCount


# --- _read_state / _write_state / _get_desired_count ------------------------

def test_read_state_valid_json(monkeypatch):
    monkeypatch.setattr(handler, "ssm", _FakeSsm(value=json.dumps({"a": 1})))
    assert handler._read_state("/p") == {"a": 1}


def test_read_state_missing_parameter_returns_empty(monkeypatch):
    monkeypatch.setattr(handler, "ssm", _FakeSsm(value=None))
    assert handler._read_state("/p") == {}


def test_read_state_corrupt_json_returns_empty(monkeypatch):
    monkeypatch.setattr(handler, "ssm", _FakeSsm(value="{not json"))
    assert handler._read_state("/p") == {}


def test_write_state_puts_string_overwrite(monkeypatch):
    fake = _FakeSsm()
    monkeypatch.setattr(handler, "ssm", fake)
    handler._write_state("/p", {"x": 2})
    assert fake.put_calls[0]["Name"] == "/p"
    assert fake.put_calls[0]["Overwrite"] is True
    assert json.loads(fake.put_calls[0]["Value"]) == {"x": 2}


def test_get_desired_count_service_missing(monkeypatch):
    monkeypatch.setattr(handler, "ecs", _FakeEcs(exists=False))
    with pytest.raises(RuntimeError, match="not found"):
        handler._get_desired_count("c", "s")


# --- handler() orchestration ------------------------------------------------

def _base_config(**overrides):
    config = {
        "cluster_name": "prod",
        "service_name": "svc",
        "min_replicas": 0,
        "max_replicas": 50,
        "ssm_path": "/state",
        "sources": {"q": {"type": "fake", "config": json.dumps({})}},
        "targets": [{"name": "q", "source": "q", "per": 100}],
        "scale_out_rules": [],
        "scale_in_rules": [],
        "scale_out_cooldown": 60,
        "scale_in_cooldown": 600,
    }
    config.update(overrides)
    return config


def _run(monkeypatch, config, adapters, ecs, ssm):
    monkeypatch.setenv("CONFIG", json.dumps(config))
    monkeypatch.setattr(handler, "ADAPTERS", adapters)
    monkeypatch.setattr(handler, "ecs", ecs)
    monkeypatch.setattr(handler, "ssm", ssm)
    return handler.handler({}, None)


def test_handler_scales_out_and_persists(monkeypatch):
    ecs = _FakeEcs(desired=2, running=2)
    ssm = _FakeSsm(value=None)
    out = _run(monkeypatch, _base_config(), {"fake": lambda cfg: 550}, ecs, ssm)
    assert out["action"] == "scale_out"
    assert out["new_desired"] == 6  # ceil(550/100)
    assert ecs.update_calls == [6]
    assert ssm.put_calls  # state persisted


def test_handler_captures_and_sanitizes_source_error(monkeypatch):
    def boom(cfg):
        raise RuntimeError("connect redis://user:pass@host failed")

    ecs = _FakeEcs(desired=3, running=3)
    ssm = _FakeSsm(value=None)
    out = _run(monkeypatch, _base_config(), {"fake": boom}, ecs, ssm)
    assert "q" in out["source_errors"]
    assert "pass" not in out["source_errors"]["q"]
    assert out["scale_in_suppressed"] is True
    assert ecs.update_calls == []  # source error suppresses scale-in; no change


def test_handler_unknown_source_type(monkeypatch):
    config = _base_config(sources={"q": {"type": "nope", "config": "{}"}})
    ecs = _FakeEcs(desired=3, running=3)
    ssm = _FakeSsm(value=None)
    out = _run(monkeypatch, config, {}, ecs, ssm)
    assert "unknown source type" in out["source_errors"]["q"]


def test_handler_source_not_defined(monkeypatch):
    config = _base_config(sources={})  # target references "q" which is undefined
    ecs = _FakeEcs(desired=3, running=3)
    ssm = _FakeSsm(value=None)
    out = _run(monkeypatch, config, {"fake": lambda cfg: 1}, ecs, ssm)
    assert out["source_errors"]["q"] == "source not defined"


def test_handler_noop_does_not_update_or_persist(monkeypatch):
    ecs = _FakeEcs(desired=3, running=3)
    ssm = _FakeSsm(value=json.dumps({"breaches": {"q": {"out": 0, "in": 0}}}))
    # metric 250 -> ceil(250/100)=3 == current; no action, breaches unchanged
    out = _run(monkeypatch, _base_config(), {"fake": lambda cfg: 250}, ecs, ssm)
    assert out["action"] == "none"
    assert ecs.update_calls == []
    assert ssm.put_calls == []  # new_state == state -> no write


def test_handler_resolves_secret_references_before_adapter(monkeypatch):
    class _FakeSsmSecret:
        def get_parameter(self, Name, WithDecryption):
            return {"Parameter": {"Value": "redis://:realpass@host:6379"}}

    monkeypatch.setattr(secret_resolver, "ssm", _FakeSsmSecret())

    received = {}

    def capturing_adapter(cfg):
        received.update(cfg)
        return 100

    config = _base_config(
        sources={"q": {"type": "fake", "config": json.dumps({"url": "ssm:/prod/redis/url"})}}
    )
    ecs = _FakeEcs(desired=2, running=2)
    ssm = _FakeSsm(value=None)
    _run(monkeypatch, config, {"fake": capturing_adapter}, ecs, ssm)

    # The adapter sees the resolved secret, never the raw reference.
    assert received["url"] == "redis://:realpass@host:6379"
