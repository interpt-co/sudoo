# Changelog

## 1.0.0 - 2026-12-05

Initial open-source release under the MIT license.

### Highlights
- Streamlined 12-tool MCP v2 server (`sudoo-mcp`, default `--profile v2`) for Odoo 16.0, 17.0, 18.0, 19.0, and 20.0.
- Full-stack direct-query SQLite v4 + FTS5 snapshot engine (`models`, `views`, `RNG schemas`, `OWL/JS`, `security`, `routes`, `artifacts`).
- Live custom module validator (`odoo_validate_module`) checking `__init__.py` package imports, manifests, Python AST/ORM pitfalls, official Odoo RelaxNG schemas, live XPath resolution, security ordering, and OWL/JS patterns.
- Curated versioned playbooks and inline gotchas covering Odoo 16.0 through Odoo 20.0 (including Odoo 20.0 unified `ir.access.csv` and `odoo.fields.Domain`).
- Pre-built Community-only SQLite v4 snapshots on GitHub Releases with automatic on-demand download and `sudoo snapshot pull`.
- Production `Dockerfile` and HTTP bridge (`--transport http-bridge` and `--transport streamable-http`).
