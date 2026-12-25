"""Find Odoo symbols (models, fields, methods, views, menus, routes, ...) by any part of their name."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

SEARCH_KINDS = (
    "model",
    "field",
    "method",
    "view",
    "owl_component",
    "js_registry",
    "security_group",
    "route",
    "action_window",
    "action_server",
    "action_report",
    "action_client",
    "menu",
    "cron",
    "mail_template",
    "sequence",
    "upgrade_util",
)
_COLUMNS = "kind, symbol, owner, source_module, summary, file_path"
# The index names one module per field or method and a few per model, but every module that adds to them counts.
# An id such as `stock.group_stock_user` belongs to the module in front of it, also when another module changes it.
_IN_MODULE = """(
    (kind = 'model' AND symbol IN (SELECT name FROM models WHERE instr(source_modules_json, '"' || ? || '"') > 0))
    OR (kind = 'field'
        AND (owner, symbol) IN (SELECT model_name, field_name FROM model_fields WHERE source_module = ?))
    OR (kind = 'method'
        AND (owner, symbol) IN (SELECT model_name, method_name FROM model_methods WHERE source_module = ?))
    OR (kind NOT IN ('model', 'field', 'method') AND (source_module = ? OR instr(symbol, ? || '.') = 1))
)"""
# "a" is part of almost every name. Of that many only the shortest are compared with each other.
_MOST_CANDIDATES = 1000


def search_symbols(
    conn: sqlite3.Connection, query: str, *, kind: str = "all", module: str | None = None, limit: int = 20
) -> list[dict[str, Any]]:
    """Symbols with the query in their name, the closest name first, then those that only mention it.

    `module` keeps what this module defines or adds to.
    """
    hits = _by_name(conn, query, kind, module)
    if not hits and "." in query:
        # `sale.view_picking_form` has the wrong module in front: look for what comes after it.
        hits = _by_name(conn, query.partition(".")[2], kind, module)
    if len(hits) < limit:
        hits += [mention for mention in _by_text(conn, query, kind, module, limit) if mention not in hits]
    return [_with_modules(conn, hit, module) for hit in hits[:limit]]


def _by_name(conn: sqlite3.Connection, query: str, kind: str, module: str | None) -> list[dict[str, Any]]:
    # The full text index knows a word only from its start, and the module is part of the word in the id of a view,
    # menu, action or group. So all names (about 50,000) are read here.
    words = query.lower().split()
    if not words:
        return []
    where, params = _limited_to(["instr(lower(owner || '.' || symbol), ?) > 0"] * len(words), words, kind, module)
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM fts_index WHERE {where} "
        "ORDER BY instr(lower(symbol), ?) > 0 DESC, length(symbol) LIMIT ?",
        [*params, max(words, key=len), _MOST_CANDIDATES],
    )
    wanted, wanted_words = " ".join(words), _spaced(query)
    return sorted((dict(r) for r in rows), key=lambda row: _closeness(row, wanted, wanted_words))


def _by_text(conn: sqlite3.Connection, query: str, kind: str, module: str | None, limit: int) -> list[dict[str, Any]]:
    """Full text search, which also finds labels, summaries and file paths."""
    tokens = re.findall(r"[A-Za-z0-9_.]+", query)[:8]
    if not tokens:
        return []
    expression = " AND ".join(f'"{token}"*' for token in tokens)
    where, params = _limited_to(["fts_index MATCH ?"], [expression], kind, module)
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM fts_index WHERE {where} ORDER BY bm25(fts_index) LIMIT ?", [*params, limit]
    )
    return [dict(r) for r in rows]


def _limited_to(conditions: list[str], params: list[Any], kind: str, module: str | None) -> tuple[str, list[Any]]:
    if kind and kind != "all":
        conditions, params = [*conditions, "kind = ?"], [*params, kind]
    if module:
        conditions, params = [*conditions, _IN_MODULE], [*params, *[module] * _IN_MODULE.count("?")]
    return " AND ".join(conditions), params


def _with_modules(conn: sqlite3.Connection, hit: dict[str, Any], module: str | None) -> dict[str, Any]:
    """The hit with all modules of a model, or with the place in `module` of a field or method."""
    kind = hit["kind"]
    if kind == "model":
        row = conn.execute("SELECT source_modules_json FROM models WHERE name = ?", (hit["symbol"],)).fetchone()
        return {**hit, "source_module": ",".join(json.loads(row[0]))} if row else hit
    if module and kind in ("field", "method"):
        where = f"model_name = ? AND {kind}_name = ? AND source_module = ?"
        place = conn.execute(
            f"SELECT file_path FROM model_{kind}s WHERE {where}", (hit["owner"], hit["symbol"], module)
        ).fetchone()
        return {**hit, "source_module": module, "file_path": place[0]}
    return hit


def _spaced(name: str) -> str:
    """`stock.view_picking_form` as separate words: "stock view picking form"."""
    return " ".join(re.findall(r"[a-z0-9]+", name.lower()))


def _closeness(row: dict[str, Any], wanted: str, wanted_words: str) -> tuple[Any, ...]:
    """Sort key: the name itself, the name without its module, a whole word in it, the start of a word, the rest."""
    symbol, owner = row["symbol"].lower(), row["owner"].lower()
    words = _spaced(symbol)
    if wanted in (symbol, f"{owner}.{symbol}"):
        rank = 0
    elif wanted == symbol.partition(".")[2] or wanted_words == words or (row["kind"], owner) == ("js_registry", wanted):
        rank = 1
    elif f" {wanted_words} " in f" {words} ":
        rank = 2
    elif f" {wanted_words}" in f" {words}":
        rank = 3
    else:
        rank = 4 if wanted in symbol else 5
    return rank, len(symbol), len(owner), symbol, owner
