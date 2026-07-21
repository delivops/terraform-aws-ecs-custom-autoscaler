# Contributing

## Development setup

The autoscaler logic lives in `lambda/` (Python) and the module wiring in the
root `*.tf` files.

```bash
# Python: install runtime + dev dependencies
python -m pip install -r lambda/requirements-dev.txt

# Run the test suite (config is in pyproject.toml)
pytest

# Lint
ruff check lambda/

# Terraform
terraform fmt -recursive
terraform init -backend=false
terraform validate
```

CI (`.github/workflows/ci.yaml`) runs all of the above on every pull request.

## Guidelines

- The scaling decision core (`lambda/handler.py::evaluate`) is a pure function —
  no AWS calls. Keep it that way; it makes the logic exhaustively unit-testable.
  AWS I/O belongs in the thin wrappers and adapters.
- Add or update tests for any behavior change. Adapters are covered with
  `fakeredis` / `responses` / stubbed boto3 clients (see `lambda/tests/`).
- Update `CHANGELOG.md` under **Unreleased**.
- `README.md`'s terraform-docs block is generated — don't edit it by hand; update
  variable `description`s and let the docs workflow regenerate it.

## Commit messages

Releases are tagged automatically from `main` using
[Conventional Commits](https://www.conventionalcommits.org/)
(`feat:`, `fix:`, `feat!:` for breaking changes, etc.).
