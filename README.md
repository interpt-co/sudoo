<!-- mcp-name: io.github.interpt-co/sudoo -->

# sudoo

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP Compatible](https://img.shields.io/badge/MCP-1.2%2B-green.svg)](https://modelcontextprotocol.io)

**Odoo intelligence MCP server and CLI for AI coding agents.**

`sudoo` gives Claude Code, Cursor, Windsurf, Gemini CLI, and other MCP clients instant, verified knowledge of **Odoo 16.0, 17.0, 18.0, 19.0, and 20.0** without grepping gigabytes of Odoo source files:

- **12 focused MCP tools** backed by direct-query **SQLite v4 + FTS5** snapshots (<25 MB RAM, most answers take a few milliseconds)
- **Full-stack coverage**: Python models/fields/methods/constraints, XML view inheritance resolution, live **XPath testing**, official Odoo **RelaxNG (`*.rng`) validation**, **OWL / JS** (OWL 2 in 16-19, OWL 3 in 20.0) components/registries/services/patches/assets, security (**`ir.model.access`/`ir.rule`** in 16-19 and unified **`ir.access.csv`** in 20.0), HTTP/JSON-RPC routes, crons, mail templates, and version-to-version diffs
- **Zero-config Community snapshots**: pre-built LGPL-3 Odoo Community snapshots (`16.0`-`20.0`) download automatically on first use from GitHub Releases (or before that with `sudoo snapshot pull`)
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

### Nothing to install: the hosted server

Add this address as a connector (MCP server) in Claude, ChatGPT or another assistant:

```
https://sudoo.io/api/v1/t/mcp
```

The app opens a page to sign in at sudoo.io. After that the assistant answers questions about Odoo, and it can work on the projects that you host there. An account costs nothing. In Claude Code:

```bash
claude mcp add --transport http --scope user sudoo-cloud https://sudoo.io/api/v1/t/mcp
```

### On your own computer

This one also checks modules in your folders. It needs [uv](https://docs.astral.sh/uv/), the program that contains `uvx`. Install uv first, once:

```bash
# Mac and Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows, in PowerShell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Open a new terminal and see if it works:

```bash
uvx --from https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip sudoo --version
```

Then add sudoo to your assistant, as shown [below](#configure-your-ai-coding-client), and close and open the app again.

**The app says `spawn uvx ENOENT`, "server disconnected" or that it cannot find `uvx`?** Apps on the desktop often do not know the folder of `uvx`, even when it works in the terminal. Ask the terminal where it is, with `which uvx` (Mac, Linux) or `where.exe uvx` (Windows), and put that whole path in the place of `uvx`:

```json
"command": "/Users/you/.local/bin/uvx"
```

On Windows, write the path with `/`, because this file does not allow a single `\`:

```json
"command": "C:/Users/you/.local/bin/uvx.exe"
```

On the first question about an Odoo version (`16.0`-`20.0`), `sudoo` downloads its Community data (~15-25 MB) into `~/.cache/sudoo/snapshots_v4/` and checks it against the published SHA-256 sums. This can take a minute.

#### The `sudoo` command

`uvx` gets the newest sudoo at every start, for which it needs the internet, and does not install it. To have the `sudoo` command in every terminal, install it. The same line with `--reinstall` gets a newer version later:

```bash
uv tool install https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip
```

With it you can download the data before the first question:

```bash
sudoo snapshot pull 18.0 19.0 20.0
# or all published Community versions:
sudoo snapshot pull --all
```

`sudoo mcp` starts the same server as `sudoo-mcp`, and `sudoo snapshot info` shows which data you have.

### Configure Your AI Coding Client

#### Claude Code
```bash
claude mcp add sudoo --scope user -- uvx --from https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip sudoo-mcp
```

`--scope user` makes it available in every folder, not only in the one where you run the command.

#### Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "sudoo": {
      "command": "uvx",
      "args": ["--from", "https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip", "sudoo-mcp"]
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
      "args": ["--from", "https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip", "sudoo-mcp"]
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
      "args": ["--from", "https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip", "sudoo-mcp"]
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
| `sudoo_cloud_deploy` | Install or update the custom modules of a branch from its git head. It keeps the data of the branch; `mode="new_build"` starts again from a fresh copy of the live data |
| `sudoo_cloud_promote` | Put a tested staging branch live |
| `sudoo_cloud_logs` | Read recent Odoo server logs from a branch |
| `sudoo_cloud_control` | Start, stop, restart, wake or sleep a branch |
| `sudoo_cloud_backups` | List the backups of a branch, take one, or put the branch back to one |

Branch arguments take a branch id (`br_...`), a stage (`production`, `staging`, `dev`) or a git branch name such as `main`. When a stage has more than one branch, the tool does nothing and returns the choices, so the wrong branch never goes live. The same holds for a name that two projects share. Every answer names the project and the branch. Without `SUDOO_CLOUD_TOKEN`, every tool except `sudoo_cloud_info` returns setup instructions instead of an error.

Use `--profile cloud` (or `SUDOO_MCP_PROFILE=cloud`) to expose only these tools.

---

## Sudoo Cloud

`sudoo` works the same on a laptop, a self-hosted server or Odoo.sh. [Sudoo Cloud](https://sudoo.io) is managed Odoo hosting from the same team, built so that an agent can take a module from your editor to production:

- Develop locally in Claude Code, Cursor or Codex with the `odoo_*` tools, then build on an isolated staging or dev branch, read the live logs, take a backup and promote, all from the same MCP session.
- Managed Odoo 16.0 to 19.0 hosted in the EU (GDPR), Community or your own Enterprise licence.
- Git staging and dev branches get sanitized (neutralized) database copies, with outgoing mail caught by Mailpit.
- Browser and CLI shell, and automatic daily backups.
- Your own AI assistant does the work over MCP: no AI key to set up, and nothing to pay us for AI.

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
   claude mcp remove sudoo
   claude mcp add sudoo --scope user -e SUDOO_CLOUD_TOKEN=<token> -- uvx --from https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip sudoo-mcp
   ```

   The first command takes away the entry without a token, because Claude Code refuses a second one with the same name. Leave it out if you did not add sudoo before. If you added it without `--scope user`, run it in the same folder as then. In other apps, add the token to the entry that is there:

   ```json
   {
     "mcpServers": {
       "sudoo": {
         "command": "uvx",
         "args": ["--from", "https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip", "sudoo-mcp"],
         "env": { "SUDOO_CLOUD_TOKEN": "<token>" }
       }
     }
   }
   ```

3. Close the app and open it again.

Or skip the local server and point your MCP client at the remote endpoint `https://sudoo.io/api/v1/t/mcp` (OAuth or Bearer token).

Build and branch control (`sudoo_cloud_deploy`, `sudoo_cloud_control`) need a token with deploy scope; read-only tokens can list projects and read logs.

---

## Using Your Own Odoo Enterprise Checkout (Local Snapshots)

Public GitHub Releases contain **Odoo Community (LGPL-3) snapshots only** and never include proprietary Odoo Enterprise code or metadata.

If you hold an Odoo Enterprise license and have your Odoo checkouts locally (e.g. `~/work/src/odoo/19.0/{odoo,enterprise}`), build full Community + Enterprise snapshots locally in ~15 seconds per version, with the [`sudoo` command](#the-sudoo-command):

```bash
sudoo snapshot build-v4 18.0 19.0 20.0 --source ~/work/src/odoo
```

It writes to the folder that the server reads. Only when you set `SUDOO_CACHE_DIR` in the settings of your app, add `--output` with that folder, because a terminal does not know those settings. Start your assistant again afterwards.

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
| `SUDOO_MCP_PROFILE` | `v2` | Which tools the assistant sees: `v2` (default, 12 intelligence tools plus the 8 cloud tools), `cloud` (only those 8) or `all` (`v2` and, when `sudoo[rag]` is installed, the search by meaning) |
| `SUDOO_MCP_TRANSPORT` | `stdio` | Transport: `stdio`, `streamable-http`, `sse`, or `http-bridge` |
| `SUDOO_MCP_PASSWORD` | *(unset)* | Password for `streamable-http` and `sse`, which do not start without one. When it is set, `http-bridge` asks for it too |
| `SUDOO_MCP_HOST` | `127.0.0.1` | Address to listen on. `127.0.0.1` is this computer only, `0.0.0.0` is every network it is in (the Docker image sets that, inside its container) |
| `SUDOO_MCP_PORT` | `8765` | Port to listen on |
| `SUDOO_CLOUD_TOKEN` | *(unset)* | Optional Sudoo Cloud agent token for the `sudoo_cloud_*` tools (`SUDOO_API_TOKEN` is read as a fallback) |
| `SUDOO_CLOUD_URL` | `https://sudoo.io` | Optional Sudoo Cloud base URL |

---

## Self-Hosting & Docker (HTTP / Cloud Bridge)

Over HTTP the server asks for a password, because its tools reach files of the computer and, with `SUDOO_CLOUD_TOKEN`, your Sudoo Cloud projects. Whoever has the password can use all of that.

```bash
# Build the image from this repository. It holds the data of all versions, so this takes some minutes
docker build -t sudoo https://github.com/interpt-co/sudoo.git

# Run as an HTTP MCP server (streamable-http), for this computer only
export SUDOO_MCP_PASSWORD=$(openssl rand -hex 24)
docker run --rm -p 127.0.0.1:8765:8765 \
  -e SUDOO_MCP_TRANSPORT=streamable-http \
  -e SUDOO_MCP_PASSWORD \
  sudoo

# Connect Claude Code to it
claude mcp add --transport http --scope user sudoo-docker http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer $SUDOO_MCP_PASSWORD"
```

To reach it from other computers, put a web server with HTTPS in front of it. Over plain HTTP, others in the same network can read the password.

The REST bridge has only the lookups in the data of the Odoo versions and no tool that reads other files, so it also runs without a password. Set `SUDOO_MCP_PASSWORD` if not everybody who reaches the address may use it. Outside Docker, start it with `uvx --from "sudoo[http] @ https://github.com/interpt-co/sudoo/archive/refs/heads/main.zip" sudoo-mcp --transport http-bridge`.

```bash
# Run the lightweight REST bridge
docker run --rm -p 127.0.0.1:8765:8765 \
  -e SUDOO_MCP_TRANSPORT=http-bridge \
  sudoo
```

The REST bridge serves:

| Endpoint | Purpose |
| :--- | :--- |
| `GET /healthz`, `GET /health` | Liveness and snapshot availability |
| `GET /v1/profiles` | Tool profile definitions |
| `POST /v1/check` | Run the module check on the files in the request: `{"version": "19.0", "files": {"my_module/__manifest__.py": "..."}}`. Send whole modules. `modules` limits the answer to some of them. With `from_version` it says what the step from that version breaks. A check ends after about half a minute: `not_checked` names the modules that there was no time for. In each module `not_read` names the files that could not be read (encrypted, broken or not there), and `not_here` the modules it builds on that the check cannot see |
| `GET /v1/tools` | Names, descriptions and JSON input schemas of the read-only `odoo_*` tools |
| `POST /v1/tool/{tool_name}` | Run one of those tools; the body is the arguments object (or `{"arguments": {...}}`). Returns `{"ok": true, "result": "..."}` |

`/v1/tool` covers `odoo_search`, `odoo_model`, `odoo_method`, `odoo_view`, `odoo_frontend`, `odoo_security`, `odoo_artifacts`, `odoo_guide` and `odoo_diff`. A call that lacks an argument gets status 422 with the missing names in `missing` and in the `error` text. The tools that read files of the host stay MCP-only: `odoo_check_module`, `odoo_read_source` and `odoo_search_source`. `/v1/check` takes the place of the first one.

---

## Development & Contributing

```bash
git clone https://github.com/interpt-co/sudoo.git
cd sudoo
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest tests/test_v4_mcp.py tests/test_mcp tests/test_cloud_tools.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT License. Copyright (c) 2026 [interpt, Lda.](https://interpt.co).
Odoo is a trademark of Odoo S.A. `sudoo` is an independent open-source project and is not affiliated with or endorsed by Odoo S.A.
