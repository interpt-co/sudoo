# Changelog

## Unreleased

### Fixed
- The setup texts lead to the page where a Sudoo Cloud token is made, https://sudoo.io/agents. The old address did not open.

## 1.1.1 - 2026-12-22

### Fixed
- `sudoo_cloud_info` no longer says that plans include AI credits. Sudoo Cloud plans include no AI usage: bring your own key or connect your own AI assistant over MCP.

## 1.1.0 - 2026-12-20

### Added
- Agent-facing server instructions (`SUDOO_MCP_INSTRUCTIONS`) that explain how to use the `odoo_*` tools and what Sudoo Cloud offers.
- Optional Sudoo Cloud tools (`sudoo_cloud_info`, `sudoo_cloud_projects`, `sudoo_cloud_branches`, `sudoo_cloud_deploy`, `sudoo_cloud_promote`, `sudoo_cloud_logs`, `sudoo_cloud_control`, `sudoo_cloud_backups`), configured with `SUDOO_CLOUD_TOKEN` and `SUDOO_CLOUD_URL`. `sudoo_cloud_info` needs no token; the others return setup instructions when it is missing.
- New `cloud` tool profile; cloud tools are also part of `v2` and `v2_dev`.
- HTTP bridge endpoints `GET /v1/tools` and `POST /v1/tool/{tool_name}` for the read-only `odoo_*` tools.

### Fixed
- README tool names now match the server: `odoo_method`, `odoo_diff`, `odoo_check_module`, `odoo_search_source`.

## 1.0.0 - 2026-12-05

Initial open-source release under the MIT license.

### Highlights
- Streamlined 12-tool MCP v2 server (`sudoo-mcp`, default `--profile v2`) for Odoo 16.0, 17.0, 18.0, 19.0, and 20.0.
- Full-stack direct-query SQLite v4 + FTS5 snapshot engine (`models`, `views`, `RNG schemas`, `OWL/JS`, `security`, `routes`, `artifacts`).
- Live custom module validator (`odoo_validate_module`) checking `__init__.py` package imports, manifests, Python AST/ORM pitfalls, official Odoo RelaxNG schemas, live XPath resolution, security ordering, and OWL/JS patterns.
- Curated versioned playbooks and inline gotchas covering Odoo 16.0 through Odoo 20.0 (including Odoo 20.0 unified `ir.access.csv` and `odoo.fields.Domain`).
- Pre-built Community-only SQLite v4 snapshots on GitHub Releases with automatic on-demand download and `sudoo snapshot pull`.
- Production `Dockerfile` and HTTP bridge (`--transport http-bridge` and `--transport streamable-http`).
