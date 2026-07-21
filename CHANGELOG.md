# Changelog

All notable changes to this module are documented here. Releases are tagged
automatically from `main` via conventional commits.

## Unreleased

### Fixed
- **Redis `GET` / `AUTO`-on-string sources** now work. The shared client enables
  `decode_responses`, so string replies convert with `float()` instead of raising
  `TypeError`. A missing key under `GET` now counts as `0`.

### Security
- **Runtime secret resolution.** Source-config values may be `ssm:<name>` or
  `secretsmanager:<name-or-arn>` references (optionally `#<json-key>`) that the
  Lambda resolves at invocation time, so credentials no longer need to sit in the
  `CONFIG` environment variable or Terraform state. IAM is auto-scoped to the
  referenced parameters/secrets; new `secret_kms_key_arns` grants `kms:Decrypt`
  for customer-managed keys. Literal values remain supported.
- Source-read errors are sanitized before logging — credentials embedded in
  Redis/HTTP URLs and `Authorization`/token strings are redacted from CloudWatch
  Logs and the decision log.
- `requests` floor raised to `>=2.32` (past CVE-2023-32681 and CVE-2024-35195).
- ARN partition is now derived from `data.aws_partition` instead of a hardcoded
  `aws`, so IAM grants work in GovCloud / China partitions.
- GitHub Actions hardened: `terraform-docs` pinned to a release tag (no `@main`),
  the docs workflow scoped to same-repo PRs with least-privilege permissions, and
  a least-privilege CI workflow added that runs the Python tests, `ruff`, and
  `terraform fmt`/`validate`.

### Added
- Optional `create_dead_letter_queue` — an SQS DLQ + async on-failure destination
  so scaling ticks that fail after Lambda's retries are captured, not lost.
- Optional `error_alarm_sns_topic_arns` — a CloudWatch alarm on the Lambda's
  `Errors` metric.
- Input validations for `schedule`, `lambda_timeout`, `lambda_memory`,
  `log_retention`, the cooldowns, and the SQS source `queue_url` format.
- Unit tests for all seven adapters and the `handler()` I/O layer, plus additional
  `evaluate()` coverage. Dev tooling: `pyproject.toml` (pytest + ruff),
  `lambda/requirements-dev.txt`.

### Changed
- Scale-in suppression is now scoped to sources that actually feed a scale-in
  decision (targets and scale-in rules). A read error on a scale-out-only source
  no longer pins the fleet at its high-water mark.
- Removed the redundant inline VPC IAM policy; ENI permissions come solely from
  the Lambda module's `attach_network_policy`.
