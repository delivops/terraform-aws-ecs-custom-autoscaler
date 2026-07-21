"""Runtime resolution of secret references in source configuration.

Source config values may be *references* instead of literal secrets, so the
actual credential never enters the Lambda's CONFIG environment variable or
Terraform state — only the reference does. Supported forms (whole value only):

    ssm:<parameter-name>                 -> SSM GetParameter (WithDecryption)
    secretsmanager:<name-or-arn>         -> Secrets Manager GetSecretValue
    ...<ref>#<json-key>                  -> parse the secret as JSON, take one key

A plain string with neither prefix is returned unchanged, so existing plaintext
configs keep working.
"""

import json

import boto3

ssm = boto3.client("ssm")
secretsmanager = boto3.client("secretsmanager")

_PREFIXES = ("ssm:", "secretsmanager:")


def resolve(obj, cache=None):
    """Recursively replace secret references in a config structure.

    `cache` (a dict) dedupes repeated references within a single invocation.
    """
    if cache is None:
        cache = {}
    if isinstance(obj, dict):
        return {k: resolve(v, cache) for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve(v, cache) for v in obj]
    if isinstance(obj, str) and obj.startswith(_PREFIXES):
        return _resolve_one(obj, cache)
    return obj


def _resolve_one(ref, cache):
    if ref in cache:
        return cache[ref]
    scheme, _, rest = ref.partition(":")
    ref_id, sep, json_key = rest.partition("#")
    if scheme == "ssm":
        value = ssm.get_parameter(Name=ref_id, WithDecryption=True)["Parameter"]["Value"]
    elif scheme == "secretsmanager":
        value = secretsmanager.get_secret_value(SecretId=ref_id)["SecretString"]
    else:  # unreachable given _PREFIXES, but keep resolve() total
        return ref
    if sep:  # a "#json-key" suffix was present
        value = json.loads(value)[json_key]
    cache[ref] = value
    return value
