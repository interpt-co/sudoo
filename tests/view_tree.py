"""A small Odoo source tree with one sales order screen, for the tests about screens."""

from __future__ import annotations

import asyncio
from pathlib import Path

from lxml import etree
from mcp.server.fastmcp import FastMCP

from sudoo.intelligence.v4_indexer import build_v4_snapshot
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.mcp.v2_tools import V4Registry, register_v2_tools

BASE = """
<record id="order_form" model="ir.ui.view">
  <field name="name">order.form</field>
  <field name="model">order</field>
  <field name="arch" type="xml">
    <form>
      <header><button name="confirm"/></header>
      <sheet><div class="oe_title big"/><field name="partner"/><field name="date"/></sheet>
    </form>
  </field>
</record>
"""


def view(xml_id: str, arch: str, inherit: str = "", extra: str = "", model: str = "order") -> str:
    parent = f'<field name="inherit_id" ref="{inherit}"/>' if inherit else ""
    return (
        f'<record id="{xml_id}" model="ir.ui.view"><field name="name">{xml_id}</field>'
        f'<field name="model">{model}</field>{parent}{extra}<field name="arch" type="xml">{arch}</field></record>'
    )


def after(anchor: str, name: str) -> str:
    return f'<field name="{anchor}" position="after"><field name="{name}"/></field>'


class Source:
    """A small Odoo source tree."""

    def __init__(self, root: Path, cache: Path | None = None) -> None:
        self.root, self.cache = root, cache or root / "cache"

    @classmethod
    def with_sales(cls, root: Path) -> Source:
        source = cls(root)
        source.module("base", [])
        source.module("sale", ["base"], {"views/order.xml": BASE})
        return source

    def module(self, name: str, depends: list[str], files: dict[str, str] | None = None) -> None:
        folder = self.root / "tree" / "odoo" / "addons" / name
        folder.mkdir(parents=True)
        for path, content in (files or {}).items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            text = f"<odoo>{content}</odoo>" if path.endswith(".xml") else content
            (folder / path).write_text(text, encoding="utf-8")
        data = [path for path in files or {} if path.endswith((".xml", ".csv"))]
        (folder / "__manifest__.py").write_text(repr({"name": name, "depends": depends, "data": data}))

    def build(self, version: str = "19.0", **options: bool) -> V4SnapshotDB:
        path = self.cache / f"{version}.sqlite"
        build_v4_snapshot(self.root / "tree", version, path, **options)
        return V4SnapshotDB(path)

    def ask(self, tool: str, **arguments: object) -> str:
        return ask(self.cache, tool, **arguments)


def ask(folder: Path, tool: str, **arguments: object) -> str:
    """The answer of a tool to an assistant, from the data in the folder. About Odoo 19.0 when no version is named."""
    server = FastMCP("test")
    register_v2_tools(server, V4Registry(folder))
    if "from_version" not in arguments:
        arguments.setdefault("version", "19.0")
    result = asyncio.run(server.call_tool(tool, arguments))
    return (result[0] if isinstance(result, tuple) else result)[0].text


def fields_of(resolved: dict) -> list[str]:
    """The names of the fields on a screen, from top to bottom."""
    return [node.get("name") for node in etree.fromstring(resolved["arch"]).iter("field")]
