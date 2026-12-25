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

`bash scripts/check.sh` runs the linter and the tests that belong to your changes. `bash scripts/install-hooks.sh` makes git run it before every push.

## Important Licensing Rule

`sudoo` is MIT-licensed and public snapshots are indexed strictly from **LGPL-3 Odoo Community** source code (`--community-only`). Never commit Odoo Enterprise source code, Enterprise-derived snapshots, or proprietary modules to this repository.

`sudoo/intelligence/view_inheritance.py` follows the behaviour that the Odoo documentation describes. Do not copy Odoo code into it: Odoo is LGPL-3.

## Publishing New Snapshots

Raise `V4_DATA_REVISION` in `sudoo/intelligence/v4_store.py` when the content of the snapshots changes. Every revision has its own GitHub release, `snapshots-v4-r<revision>`, so an installed sudoo keeps the data it was made for. Until the release exists, sudoo uses the previous data.

```bash
sudoo snapshot build-v4 16.0 17.0 18.0 19.0 20.0 --community-only --source <odoo checkouts> --output dist/snapshots
cd dist/snapshots && gzip -9 -n -k *.sqlite && sha256sum *.sqlite.gz > SHA256SUMS.txt
gh release create snapshots-v4-r2 *.sqlite.gz SHA256SUMS.txt --latest=false \
  --title "Odoo Community snapshots, revision 2" --notes "Indexed from LGPL-3 Odoo Community source code only."
```

Publish the data first, and only then push to `main` or tag a release: the Docker image takes the snapshots in while it is built, and that build fails as long as the data of the current revision is not there. A server that runs an older image keeps the data of that image until it gets the new one.

## Releasing

Raise the version in `pyproject.toml` and at both places in `server.json`, then tag it as `v<version>`. The MCP Registry sends people to exactly the version in `server.json`, and an entry that is published keeps its command, so a change of that command reaches nobody without a new version.

## Pull Requests

1. Keep PRs focused and include unit tests for new rules, validator checks, or MCP tools.
2. Ensure `ruff check`, `ruff format --check`, and `pytest` pass locally.
3. Update `README.md` or playbooks if you add a new Odoo version gotcha or MCP tool.
