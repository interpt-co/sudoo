<!-- mcp-name: io.github.interpt-co/sudoo -->

# sudoo

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP Compatible](https://img.shields.io/badge/MCP-1.2%2B-green.svg)](https://modelcontextprotocol.io)

**Odoo intelligence MCP server and CLI for AI coding agents.**

`sudoo` gives Claude Code, Cursor, Windsurf, Gemini CLI, and other MCP clients instant, verified knowledge of **Odoo 16.0, 17.0, 18.0, 19.0, and 20.0** without grepping gigabytes of Odoo source files:

- **12 focused MCP tools** backed by direct-query **SQLite v4 + FTS5** snapshots (<25 MB RAM, ~1-5 ms per query)
- **Full-stack coverage**: Python models/fields/methods/constraints, XML view inheritance resolution, live **XPath testing**, official Odoo **RelaxNG (`*.rng`) validation**, **OWL 2 / JS** components/registries/services/patches/assets, security (**`ir.model.access`/`ir.rule`** in 16-19 and unified **`ir.access.csv`** in 20.0), HTTP/JSON-RPC routes, crons, mail templates, and version-to-version diffs
- **Zero-config Community snapshots**: pre-built LGPL-3 Odoo Community snapshots (`16.0`-`20.0`) download automatically on first use from GitHub Releases (or pre-fetch with `sudoo snapshot pull`)
- **BYO Enterprise support**: build local Enterprise-aware snapshots directly from your own licensed Odoo checkout with `sudoo snapshot build-v4`
- **Built-in static + snapshot validator (`odoo_validate_module`)**: catches missing `__init__.py` imports, broken XPaths, RelaxNG schema violations, deprecated APIs (`<tree>`, `attrs=`, `odoo.osv`, `numbercall`, `category_id`, `tax_id`), security ordering bugs, and N+1 ORM loops before you ever touch `odoo-bin`

---

## Real-Odoo Benchmark Results

Evaluated across **178 real-Odoo runs** (12 Community + 6 Enterprise tasks across Odoo `18.0`, `19.0`, and `20.0`, graded via live `odoo-bin -i <module> --test-tags` inside fresh PostgreSQL databases):

| Model | Arm | Pass@1 (12 Hard Tasks) | Avg Score | Avg Time | Avg Cost | Tokens |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `Claude Haiku` | `no_tools` | 67% | 73.4 | 60.0s | $0.210 | 176k |
| `Claude Haiku` | `raw_source` (grep Odoo) | 100% | 97.8 | 105.1s | $0.279 | 876k |
| **`Claude Haiku`** | **`sudoo` (v2 MCP)** | **100%** | **98.1** | **61.1s** | **$0.158** | **464k** |
| `Claude Sonnet` | `raw_source` (grep Odoo) | 100% | 97.8 | 107.4s | $0.637 | 642k |
| `Gemini 3.5 Flash-Lite` | `no_tools` | 50% | 59.9 | 32.8s | $0.032 | 240k |
| **`Gemini 3.5 Flash-Lite`** | **`sudoo` (v2 MCP)** | **83%** | **90.2** | **51.8s** | **$0.055** | **730k** |
| `Gemini 3.1 Pro Preview` | `no_tools` | 50% | 60.1 | 68.4s | $0.178 | 110k |
| **`Gemini 3.1 Pro Preview`** | **`sudoo` (v2 MCP)** | **83%** *(100% Ent)* | **87.3** | **100.8s** | **$0.288** | **454k** |

`Claude Haiku + sudoo` achieves **100% Pass@1** (18/18 overall) while running **1.76x faster** and **4x cheaper** than `Claude Sonnet` reading raw Odoo source.

---

## Quick Start

### Zero-install via `uvx` (Recommended)

```bash
uvx --from sudoo sudoo-mcp
```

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

## MCP Tools (Default 12-Tool `v2` Profile)

| Tool | Purpose |
| :--- | :--- |
| `odoo_guide` | Version-specific playbooks & gotchas (`orm`, `views`, `owl_js`, `security`, `routes`, `migrations`, `reports_mail_cron`, `tests`, `performance`, `deployment`) |
| `odoo_search` | Sub-5ms FTS5 full-text search across models, fields, methods, views, OWL components, registries, security, routes, and artifacts |
| `odoo_model` | Full model schema with per-module provenance, field types/relations/compute deps, method override stack (`super()`), constraints, and inline gotchas |
| `odoo_view` | Resolve full inherited XML view architecture (`inherit_id` chain) and live-test XPath expressions + RelaxNG validity |
| `odoo_frontend` | Inspect OWL 2 components, `registry.category(...)` entries, JS services, `patch()` targets, static QWeb templates, and manifest `assets` bundles |
| `odoo_security` | Inspect `ir.model.access`, `ir.rule`, `res.groups`, `res.groups.privilege` (19.0+), and unified `ir.access.csv` (20.0+) |
| `odoo_routes` | Query HTTP/JSON/JSON-RPC controller routes, auth modes, HTTP methods, and CSRF settings |
| `odoo_artifacts` | Search `ir.actions.*`, `ir.ui.menu`, `ir.cron`, `mail.template`, `ir.sequence`, and XMLIDs |
| `odoo_diff_versions` | Compare models, fields, methods, views, and curated breaking changes between any two Odoo versions (e.g. `18.0 -> 19.0`, `19.0 -> 20.0`) |
| `odoo_validate_module` | Deep static + snapshot validation on a custom module folder: `__init__.py` imports, manifest, AST/ORM pitfalls, RelaxNG, live XPath, security, OWL/JS, and migrations |
| `odoo_read_source` | Bounded source-file reader (line range) when you need exact reference implementation from a local `ODOO_SOURCE_PATH` checkout |
| `odoo_grep_source` | Bounded ripgrep search across a local `ODOO_SOURCE_PATH` checkout |

---

## Using Your Own Odoo Enterprise Checkout (Local Snapshots)

Public GitHub Releases contain **Odoo Community (LGPL-3) snapshots only** and never include proprietary Odoo Enterprise code or metadata.

If you hold an Odoo Enterprise license and have your Odoo checkouts locally (e.g. `~/work/src/odoo/19.0/{odoo,enterprise}`), build full Community + Enterprise snapshots locally in ~15 seconds per version:

```bash
sudoo snapshot build-v4 18.0 19.0 20.0 \
  --source ~/work/src/odoo \
  --output ~/.cache/sudoo/snapshots_v4
```

Then optionally pass `ODOO_SOURCE_PATH=~/work/src/odoo` in your MCP env if you also want `odoo_read_source` / `odoo_grep_source` enabled.

---

## Configuration & Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `SUDOO_CACHE_DIR` | `~/.cache/sudoo/snapshots_v4` | Directory containing `<version>.sqlite` v4 snapshots |
| `SUDOO_AUTO_DOWNLOAD` | `1` | Set to `0` to disable automatic snapshot downloads from GitHub Releases |
| `SUDOO_SNAPSHOT_BASE_URL` | `https://github.com/interpt-co/sudoo/releases/download/snapshots-v4` | Custom mirror URL for `<version>.sqlite.gz` + `SHA256SUMS.txt` |
| `ODOO_SOURCE_PATH` | *(unset)* | Optional local Odoo source root for `odoo_read_source`, `odoo_grep_source`, and `build-v4` |
| `SUDOO_MCP_PROFILE` | `v2` | Tool profile (`v2` default 12 tools, or `dev`, `upgrade`, `all`) |
| `SUDOO_MCP_TRANSPORT` | `stdio` | Transport: `stdio`, `streamable-http`, `sse`, or `http-bridge` |

---

## Self-Hosting & Docker (HTTP / Cloud Bridge)

```bash
# Run as an HTTP MCP server (streamable-http)
docker run --rm -p 8765:8765 \
  -e SUDOO_MCP_TRANSPORT=streamable-http \
  ghcr.io/interpt-co/sudoo:latest

# Run the lightweight REST bridge (GET /healthz, POST /v1/analyze)
docker run --rm -p 8765:8765 \
  -e SUDOO_MCP_TRANSPORT=http-bridge \
  ghcr.io/interpt-co/sudoo:latest
```

---

## Development & Contributing

```bash
git clone https://github.com/interpt-co/sudoo.git
cd sudoo
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest tests/test_v4_mcp.py tests/test_revival_upgrades.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT License. Copyright (c) 2026 [interpt, Lda.](https://interpt.co).
Odoo is a trademark of Odoo S.A. `sudoo` is an independent open-source project and is not affiliated with or endorsed by Odoo S.A.
