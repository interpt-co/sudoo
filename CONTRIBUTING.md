# Contributing to sudoo

Thanks for helping make Odoo development with AI coding agents faster and more reliable.

## Development Setup

```bash
git clone https://github.com/interpt-co/sudoo.git
cd sudoo
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pre-commit install
```

## Running Tests & Linters

```bash
ruff check sudoo tests
ruff format --check sudoo tests
pytest --ignore=tests/test_rag
```

`bash scripts/check.sh` runs the linter and the tests that belong to your changes. `bash scripts/install-hooks.sh` makes git run it before every push.

## Facts About Odoo Versions

What changed from one Odoo version to the next is written in one place, `sudoo/knowledge/data/<from>_to_<to>.yaml`. The guide, `odoo_diff`, `odoo_check_module` and `sudoo migrate` read it from there. Do not write such a fact into the code or into another text.

- `changes` holds the rules. `do` says what to write from the new version on, and `before` what to write in older versions. Both are shown in the checklist of `odoo_guide` for the version that is asked for, so each must be right without the other. Use `until` for a rule that a later step replaces.
- `code` lists what stands in a file that still has the old form, and `view.xpath` finds it in a view. `sudoo migrate analyze` looks for it in all files of a module, and `odoo_check_module` calls it an error when the rule is `critical`. So put only something into `code` that is never right in the new version, for example a name with its bracket (`toggle_active(`). What can be right as well goes into `maybe`.
- `field_renames`, `field_removals`, `model_renames`, `model_removals`, `module_merges` and `module_removals` are checked against real Odoo. `model`, `field`, `old` and `module` can be a list of names. A module that went into another one, or got a new name, is a merge and not a removal. When the new place is only in Odoo Enterprise, say so in the `note`.
- `enterprise` at a field names the module of Odoo Enterprise that still has a field of the old name. The module check then calls it an error only when it knows every module in `depends`.
- `field_returns` and `module_returns` name what an earlier list removed and this version has again.

Look every fact up in the Odoo source of both versions. After a change to a list, write down again where the names exist, from the Community snapshots:

```bash
sudoo snapshot pull --all
python -m tests.test_knowledge.version_facts
pytest tests/test_knowledge
```

The tests fail when a name is not in the old version, is still in the new one, or when a module that is gone is missing in the list. They cannot tell where a module went: look in the git history of Odoo (`git log --diff-filter=DR --name-status -- addons/<module>/__manifest__.py`). CI looks the names up again in the published snapshots. When you index a newer Odoo source for the snapshots, run the same commands, so the lists follow.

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
3. Update `README.md` if you add an MCP tool, and the change lists if you add a fact about an Odoo version.
