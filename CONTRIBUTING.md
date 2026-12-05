# Contributing to sudoo

Thanks for helping make Odoo development with AI coding agents faster and more reliable.

## Development Setup

```bash
git clone https://github.com/interpt-co/sudoo.git
cd sudoo
uv venv && source .venv/bin/activate
uv pip install -e ".[dev,mcp]"
pre-commit install
```

## Running Tests & Linters

```bash
ruff check sudoo tests
ruff format --check sudoo tests
pytest --ignore=tests/test_rag
```

## Important Licensing Rule

`sudoo` is MIT-licensed and public snapshots are indexed strictly from **LGPL-3 Odoo Community** source code (`--community-only`). Never commit Odoo Enterprise source code, Enterprise-derived snapshots, or proprietary modules to this repository.

## Pull Requests

1. Keep PRs focused and include unit tests for new rules, validator checks, or MCP tools.
2. Ensure `ruff check`, `ruff format --check`, and `pytest` pass locally.
3. Update `README.md` or playbooks if you add a new Odoo version gotcha or MCP tool.
