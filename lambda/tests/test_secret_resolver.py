"""Tests for runtime secret reference resolution."""

import json

import pytest
import secret_resolver


class _FakeSsm:
    def __init__(self, params):
        self._params = params
        self.calls = 0

    def get_parameter(self, Name, WithDecryption):
        self.calls += 1
        assert WithDecryption is True
        return {"Parameter": {"Value": self._params[Name]}}


class _FakeSecretsManager:
    def __init__(self, secrets):
        self._secrets = secrets
        self.calls = 0

    def get_secret_value(self, SecretId):
        self.calls += 1
        return {"SecretString": self._secrets[SecretId]}


@pytest.fixture
def fake_clients(monkeypatch):
    ssm = _FakeSsm({"/prod/redis/url": "redis://:p@host:6379"})
    sm = _FakeSecretsManager({
        "prod/api-token": "Bearer abc123",
        "prod/creds": json.dumps({"user": "u", "pass": "s3cret"}),
        "arn:aws:secretsmanager:us-east-1:1:secret:full-AbCdEf": "by-arn",
    })
    monkeypatch.setattr(secret_resolver, "ssm", ssm)
    monkeypatch.setattr(secret_resolver, "secretsmanager", sm)
    return ssm, sm


def test_plain_values_pass_through(fake_clients):
    cfg = {"url": "redis://host:6379", "command": "LLEN", "n": 5, "flag": True}
    assert secret_resolver.resolve(cfg) == cfg


def test_ssm_reference_resolved(fake_clients):
    out = secret_resolver.resolve({"url": "ssm:/prod/redis/url"})
    assert out == {"url": "redis://:p@host:6379"}


def test_secretsmanager_reference_resolved(fake_clients):
    out = secret_resolver.resolve({"headers": {"Authorization": "secretsmanager:prod/api-token"}})
    assert out == {"headers": {"Authorization": "Bearer abc123"}}


def test_secretsmanager_by_arn(fake_clients):
    out = secret_resolver.resolve(
        "secretsmanager:arn:aws:secretsmanager:us-east-1:1:secret:full-AbCdEf"
    )
    assert out == "by-arn"


def test_json_key_extraction(fake_clients):
    out = secret_resolver.resolve({"password": "secretsmanager:prod/creds#pass"})
    assert out == {"password": "s3cret"}


def test_nested_lists_and_dicts(fake_clients):
    out = secret_resolver.resolve(
        {"keys": ["plain", "ssm:/prod/redis/url"], "nested": {"tok": "secretsmanager:prod/api-token"}}
    )
    assert out["keys"] == ["plain", "redis://:p@host:6379"]
    assert out["nested"]["tok"] == "Bearer abc123"


def test_cache_dedupes_repeated_reference(fake_clients):
    ssm, _ = fake_clients
    cache = {}
    secret_resolver.resolve({"a": "ssm:/prod/redis/url", "b": "ssm:/prod/redis/url"}, cache)
    assert ssm.calls == 1  # second reference served from cache


def test_missing_parameter_raises(fake_clients):
    with pytest.raises(KeyError):
        secret_resolver.resolve({"url": "ssm:/does/not/exist"})
