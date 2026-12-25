<!-- mcp-name: io.github.interpt-co/sudoo -->

# sudoo

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP Compatible](https://img.shields.io/badge/MCP-1.2%2B-green.svg)](https://modelcontextprotocol.io)

**Odoo intelligence MCP server and CLI for AI coding agents.**

`sudoo` gives Claude Code, Cursor, Windsurf, Gemini CLI, and other MCP clients instant, verified knowledge of **Odoo 16.0, 17.0, 18.0, 19.0, and 20.0** without grepping gigabytes of Odoo source files:

- **12 focused MCP tools** backed by direct-query **SQLite v4 + FTS5** snapshots (<25 MB RAM, most answers take a few milliseconds)
- **Full-stack coverage**: Python models/fields/methods/constraints, XML view inheritance resolution, live **XPath testing**, official Odoo **RelaxNG (`*.rng`) validation**, **OWL / JS** (OWL 2 in 16-19, OWL 3 in 20.0) components/registries/services/patches/assets, security (**`ir.model.access`/`ir.rule`** in 16-19 and unified **`ir.access.csv`** in 20.0), HTTP/JSON-RPC routes, crons, mail templates, and version-to-version diffs
- **Zero-config Community snapshots**: pre-built LGPL-3 Odoo Community snapshots (`16.0`-`20.0`) download automatically on first use from GitHub Releases (or pre-fetch with `sudoo snapshot pull`)
- **BYO Enterprise support**: build local Enterprise-aware snapshots directly from your own licensed Odoo checkout with `sudoo snapshot build-v4`
- **Built-in static + snapshot validator (`odoo_check_module`)**: catches missing `__init__.py` imports, broken XPaths, RelaxNG schema violations, fields that do not exist, removed APIs (`<tree>`, `attrs=`, `_sql_constraints`, `numbercall`, `category_id`, `tax_id`), files missing from the manifest, security ordering bugs, and N+1 ORM loops before you ever touch `odoo-bin`. Only the modules your manifest depends on count as installed, and what the snapshot cannot see (Enterprise, other custom modules) is reported as a warning that says so
- **Optional [Sudoo Cloud](https://sudoo.io) tools**: with a `SUDOO_CLOUD_TOKEN`, the same agent session can build, inspect, control and back up branches of a managed Odoo project. Without a token, nothing changes: `sudoo` is MIT-licensed and needs no account

---

## Real-Odoo Benchmark Results

The agent writes a module, and a real Odoo installs it in an empty database and runs hidden tests on it (`odoo-bin -i <module> --test-tags`). The table has ten hard tasks for Odoo `18.0`, `19.0` and `20.0`, with the first run of each task:

| Model | Arm | Passed | Avg Score | Avg Time | Avg Cost | Tokens |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `Claude Haiku` | `no_tools` | 7 of 10 | 76.1 | 62s | $0.216 | 181k |
| `Claude Haiku` | `raw_source` (grep Odoo) | 10 of 10 | 98.2 | 91s | $0.227 | 743k |
| `Claude Haiku` | `sudoo` | 10 of 10 | 98.2 | 60s | $0.144 | 468k |
| `Claude Sonnet` | `raw_source` (grep Odoo) | 10 of 10 | 98.2 | 100s | $0.576 | 542k |
| `Claude Sonnet` | `sudoo` | 9 of 10 | 97.6 | 95s | $0.588 | 624k |
| `Gemini 3.1 Pro Preview` | `no_tools` | 5 of 10 | 60.4 | 73s | $0.143 | 121k |
| `Gemini 3.1 Pro Preview` | `sudoo` | 9 of 10 | 89.8 | 92s | $0.179 | 416k |
| `Gemini 3 Flash Preview` | `no_tools` | 2 of 10 | 50.7 | 36s | $0.027 | 96k |
| `Gemini 3 Flash Preview` | `sudoo` | 5 of 10 | 68.1 | 53s | $0.045 | 411k |
| `Gemini 3.5 Flash-Lite` | `no_tools` | 5 of 9 | 64.1 | 33s | $0.011 | 229k |
| `Gemini 3.5 Flash-Lite` | `sudoo` | 5 of 9 | 75.0 | 52s | $0.019 | 690k |

What to know before you compare:

- These runs are from December 2026 with sudoo 1.0. The `sudoo` arm had more than a new installation has: snapshots that included Odoo Enterprise, and the full Odoo source behind `odoo_read_source` and `odoo_search_source`. Agents used those two tools in 29 of its 49 runs.
- Six of the ten tasks need Odoo Enterprise. They are private, so nobody else can repeat that part. The other four are `t02`, `t03`, `t06` and `t10` in [`evals/tasks`](evals/tasks).
- `Gemini 3.5 Flash-Lite` was run on nine of the ten tasks.
- `t04` and `t08` are not counted. At the time, one named a file that Odoo 20.0 no longer has, and the other accepted a screen that did not open in 20.0. Both are corrected, and `python -m evals run` now gives the `sudoo` arm only what a new installation has. The new form has not been run with agents yet.

---

## Quick Start

### Zero-install via `uvx` (Recommended)

```bash
uvx --from sudoo sudoo-mcp
```

`sudoo mcp` starts the same server.

Or install globally with `pip` / `uv`:

```bash
uv tool install sudoo
# or: pip install sudoo
```

On the first MCP tool call for any Odoo version (`16.0`-`20.0`), `sudoo` automatically downloads the verified Community SQLite v4 snapshot (~15-25 MB compressed) into `~/.cache/sudoo/snapshots_v4/`. To pre-download explicitly:

```bash
sudoo snapshot pull 18.0 19.0 20.0
# or all published Community versions:
sudoo snapshot pull --all
```

### Configure Your AI Coding Client

#### Claude Code
```bash
claude mcp add sudoo -- uvx --from sudoo sudoo-mcp
```

#### Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "sudoo": {
      "command": "uvx",
      "args": ["--from", "sudoo", "sudoo-mcp"]
    }
  }
}
```

#### Claude Desktop (`claude_desktop_config.json`) & Windsurf
```json
{
  "mcpServers": {
    "sudoo": {
      "command": "uvx",
      "args": ["--from", "sudoo", "sudoo-mcp"]
    }
  }
}
```

#### Gemini CLI (`.gemini/settings.json`)
```json
{
  "mcpServers": {
    "sudoo": {
      "command": "uvx",
      "args": ["--from", "sudoo", "sudoo-mcp"]
    }
  }
}
```

---

## MCP Tools (Default `v2` Profile)

### Odoo intelligence (12 tools, no account needed)

| Tool | Purpose |
| :--- | :--- |
| `odoo_guide` | Version-specific playbooks & gotchas (`orm`, `views`, `owl`, `assets`, `security`, `controllers`, `reports`, `cron`, `migrations`, `upgrade_util`, `tests`, `performance`, `deployment`) |
| `odoo_search` | Find models, fields, methods, views, OWL components, registries, security, HTTP routes (`kind=route`), and artifacts by any part of their name, with or without the module, the closest name first |
| `odoo_method` | One method's signature, `super()` override chain across modules, mixins and Odoo's own base code, complete source code and source location |
| `odoo_model` | Full model schema with per-module provenance, own and inherited fields (types, relations, compute, values), method override stack (`super()`), constraints, and inline gotchas |
| `odoo_view` | Resolve full inherited XML view architecture (`inherit_id` chain) and live-test XPath expressions + RelaxNG validity |
| `odoo_frontend` | Inspect OWL components (OWL 2 in 16.0-19.0, OWL 3 in 20.0), `registry.category(...)` entries, JS services, `patch()` targets, static QWeb templates, and manifest `assets` bundles |
| `odoo_security` | Inspect `ir.model.access`, `ir.rule`, `res.groups`, `res.groups.privilege` (19.0+), and unified `ir.access.csv` (20.0+) |
| `odoo_artifacts` | Search HTTP routes (with the handler that a route changes), `ir.actions.*`, `ir.ui.menu`, `ir.cron`, `mail.template`, `ir.sequence`, and XMLIDs |
| `odoo_diff` | Compare a model or a view between any two Odoo versions (e.g. `18.0 -> 19.0`, `19.0 -> 20.0`): what was removed or is new, what changed about each field, method signatures, and curated breaking changes |
| `odoo_check_module` | Deep static + snapshot validation on a custom module folder: `__init__.py` imports, manifest, AST/ORM pitfalls, RelaxNG, live XPath, security, OWL/JS, and migrations |
| `odoo_read_source` | Bounded source-file reader (line range) when you need exact reference implementation from a local `ODOO_SOURCE_PATH` checkout |
| `odoo_search_source` | Bounded ripgrep search across a local `ODOO_SOURCE_PATH` checkout |

Long answers (a method with many overrides, a big form, all fields of a model) come in parts: the answer says how many there are, and the same call with `part=2` gives the next one.

### Sudoo Cloud (optional, 8 tools)

| Tool | Purpose |
| :--- | :--- |
| `sudoo_cloud_info` | Sudoo Cloud overview, Odoo.sh comparison, pricing and token setup. Works without a token |
| `sudoo_cloud_projects` | List your Odoo projects with branches, URLs and statuses |
| `sudoo_cloud_branches` | List the production, staging and dev branches of one project |
| `sudoo_cloud_deploy` | Rebuild and reload custom modules on a branch from its git head |
| `sudoo_cloud_promote` | Promote a tested staging branch to production |
| `sudoo_cloud_logs` | Read recent Odoo server logs from a branch |
| `sudoo_cloud_control` | Start, stop, restart, wake or sleep a branch |
| `sudoo_cloud_backups` | List or create branch backups |

Branch arguments take a branch id (`br_...`), a stage (`production`, `staging`, `dev`) or a git branch name such as `main`. Without `SUDOO_CLOUD_TOKEN`, every tool except `sudoo_cloud_info` returns setup instructions instead of an error. `sudoo_cloud_promote` and `sudoo_cloud_backups` report `"available": false` when your Sudoo Cloud server does not expose those actions over MCP yet; use the console for them in that case.

Use `--profile cloud` (or `SUDOO_MCP_PROFILE=cloud`) to expose only these tools.

---

## Sudoo Cloud

`sudoo` works the same on a laptop, a self-hosted server or Odoo.sh. [Sudoo Cloud](https://sudoo.io) is managed Odoo hosting from the same team, built so that an agent can take a module from your editor to production:

- Develop locally in Claude Code, Cursor or Codex with the `odoo_*` tools, then build on an isolated staging or dev branch, read the live logs, take a backup and promote, all from the same MCP session.
- Managed Odoo 16.0 to 19.0 hosted in the EU (GDPR), Community or your own Enterprise licence.
- Git staging and dev branches get sanitized (neutralized) database copies, with outgoing mail caught by Mailpit.
- Browser and CLI shell, automatic daily backups, and bring-your-own-key AI with no markup.

| Plan | EUR / month, excluding VAT | Workers | Storage | Branches |
| :--- | ---: | ---: | ---: | :--- |
| Starter | 49 | 2 | 20 GB | 1 production, 1 staging, 1 dev |
| Growth | 99 | 4 | 60 GB | 1 production, 2 staging, 3 dev |
| Scale | 249 | 8 | 200 GB | 1 production, 4 staging, up to 10 dev |

Each plan is one flat monthly price. Odoo.sh bills workers, storage and extra staging branches separately, so its cost grows with each of them.

### Connect your agent

1. Create an agent token at [sudoo.io/agents](https://sudoo.io/agents).
2. Pass it to the local server:

   ```bash
   claude mcp add sudoo -e SUDOO_CLOUD_TOKEN=<token> -- uvx --from sudoo sudoo-mcp
   ```

   ```json
   {
     "mcpServers": {
       "sudoo": {
         "command": "uvx",
         "args": ["--from", "sudoo", "sudoo-mcp"],
         "env": { "SUDOO_CLOUD_TOKEN": "<token>" }
       }
     }
   }
   ```

Or skip the local server and point your MCP client at the remote endpoint `https://sudoo.io/api/v1/t/mcp` (OAuth or Bearer token).

Build and branch control (`sudoo_cloud_deploy`, `sudoo_cloud_control`) need a token with deploy scope; read-only tokens can list projects and read logs.

---

## Using Your Own Odoo Enterprise Checkout (Local Snapshots)

Public GitHub Releases contain **Odoo Community (LGPL-3) snapshots only** and never include proprietary Odoo Enterprise code or metadata.

If you hold an Odoo Enterprise license and have your Odoo checkouts locally (e.g. `~/work/src/odoo/19.0/{odoo,enterprise}`), build full Community + Enterprise snapshots locally in ~15 seconds per version:

```bash
sudoo snapshot build-v4 18.0 19.0 20.0 \
  --source ~/work/src/odoo \
  --output ~/.cache/sudoo/snapshots_v4
```

Build them again after you update sudoo to a version with new snapshot data. `odoo_view` says so when your files are older. sudoo never replaces data built with Enterprise by a download. Data built with `--community-only` counts as downloaded data, so newer published data takes its place.

Then optionally pass `ODOO_SOURCE_PATH=~/work/src/odoo` in your MCP env if you also want `odoo_read_source` / `odoo_search_source` enabled.

---

## Configuration & Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `SUDOO_CACHE_DIR` | `~/.cache/sudoo/snapshots_v4` | Directory containing `<version>.sqlite` v4 snapshots |
| `SUDOO_AUTO_DOWNLOAD` | `1` | Set to `0` to disable automatic snapshot downloads from GitHub Releases |
| `SUDOO_SNAPSHOT_BASE_URL` | `https://github.com/interpt-co/sudoo/releases/download/snapshots-v4-r2` | Custom mirror URL for `<version>.sqlite.gz` + `SHA256SUMS.txt` |
| `ODOO_SOURCE_PATH` | *(unset)* | Optional local Odoo source root for `odoo_read_source`, `odoo_search_source`, and `build-v4` |
| `SUDOO_MCP_PROFILE` | `v2` | Tool profile: `v2` (default, 12 intelligence tools plus the 8 cloud tools), `v2_dev`, `cloud`, `dev`, `upgrade`, `intelligence`, `workspace` or `all` |
| `SUDOO_MCP_TRANSPORT` | `stdio` | Transport: `stdio`, `streamable-http`, `sse`, or `http-bridge` |
| `SUDOO_CLOUD_TOKEN` | *(unset)* | Optional Sudoo Cloud agent token for the `sudoo_cloud_*` tools (`SUDOO_API_TOKEN` is read as a fallback) |
| `SUDOO_CLOUD_URL` | `https://sudoo.io` | Optional Sudoo Cloud base URL |

---

## Self-Hosting & Docker (HTTP / Cloud Bridge)

```bash
# Run as an HTTP MCP server (streamable-http)
docker run --rm -p 8765:8765 \
  -e SUDOO_MCP_TRANSPORT=streamable-http \
  ghcr.io/interpt-co/sudoo:latest

# Run the lightweight REST bridge
docker run --rm -p 8765:8765 \
  -e SUDOO_MCP_TRANSPORT=http-bridge \
  ghcr.io/interpt-co/sudoo:latest
```

The REST bridge serves:

| Endpoint | Purpose |
| :--- | :--- |
| `GET /healthz`, `GET /health` | Liveness and snapshot availability |
| `GET /v1/profiles` | Tool profile definitions |
| `POST /v1/analyze` | Upgrade and development analysis used by Sudoo Cloud |
| `GET /v1/tools` | Names, descriptions and JSON input schemas of the read-only `odoo_*` tools |
| `POST /v1/tool/{tool_name}` | Run one of those tools; the body is the arguments object (or `{"arguments": {...}}`). Returns `{"ok": true, "result": "..."}` |

`/v1/tool` covers `odoo_search`, `odoo_model`, `odoo_method`, `odoo_view`, `odoo_frontend`, `odoo_security`, `odoo_artifacts`, `odoo_guide`, `odoo_diff` and `odoo_check_module`. The source-reading tools stay MCP-only.

---

## Development & Contributing

```bash
git clone https://github.com/interpt-co/sudoo.git
cd sudoo
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest tests/test_v4_mcp.py tests/test_revival_upgrades.py tests/test_cloud_tools.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT License. Copyright (c) 2026 [interpt, Lda.](https://interpt.co).
Odoo is a trademark of Odoo S.A. `sudoo` is an independent open-source project and is not affiliated with or endorsed by Odoo S.A.
