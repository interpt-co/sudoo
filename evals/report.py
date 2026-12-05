"""Scorecard reporting for Sudoo MCP effectiveness benchmarks."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def load_results_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _avg(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def render_markdown_report(rows: list[dict[str, Any]], title: str = "Sudoo MCP Effectiveness Scorecard") -> str:
    """Render a comprehensive comparison report across arms, models, versions, and layers."""
    if not rows:
        return f"# {title}\n\nNo evaluation results found.\n"

    lines: list[str] = [
        f"# {title}",
        "",
        f"Total runs: **{len(rows)}**",
        "",
        "## Summary by Arm & Model",
        "",
        "| Arm | Provider / Model | Runs | Pass@1 | Avg Score | Install OK | Avg Static | Avg Tokens | Avg Cost | Avg Secs | Avg Calls (MCP / RawSrc) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[(r["arm"], r["provider"], r["model"])].append(r)

    for (arm, provider, model), items in sorted(grouped.items()):
        n = len(items)
        pass_rate = 100.0 * sum(1 for x in items if x["grade"]["pass_at_1"]) / n
        avg_score = _avg([float(x["grade"]["overall_score"]) for x in items])
        inst_rate = 100.0 * sum(1 for x in items if x["grade"]["install_ok"]) / n
        avg_static = 100.0 * _avg([float(x["grade"]["static_score"]) for x in items])
        avg_tok = _avg([float(x["telemetry"]["total_tokens"]) for x in items])
        avg_cost = _avg([float(x["telemetry"]["cost_usd"]) for x in items])
        avg_sec = _avg([float(x["telemetry"]["wall_seconds"]) for x in items])
        avg_calls = _avg([float(x["telemetry"]["total_tool_calls"]) for x in items])
        avg_mcp = _avg([float(x["telemetry"]["mcp_calls"]) for x in items])
        avg_raw = _avg([float(x["telemetry"]["raw_source_reads"]) for x in items])
        lines.append(
            f"| `{arm}` | `{provider}/{model}` | {n} | {pass_rate:.0f}% | {avg_score:.1f} | "
            f"{inst_rate:.0f}% | {avg_static:.0f}% | {avg_tok:,.0f} | \\${avg_cost:.4f} | "
            f"{avg_sec:.1f}s | {avg_calls:.1f} ({avg_mcp:.1f} / {avg_raw:.1f}) |"
        )

    # Breakdown by Odoo Version
    lines.extend(
        [
            "",
            "## Score Breakdown by Odoo Version",
            "",
            "| Version | Arm | Model | Runs | Pass@1 | Avg Score | Avg Secs | Avg Cost |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    by_ver: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_ver[(r["version"], r["arm"], r["model"])].append(r)
    for (ver, arm, model), items in sorted(by_ver.items()):
        n = len(items)
        pr = 100.0 * sum(1 for x in items if x["grade"]["pass_at_1"]) / n
        sc = _avg([float(x["grade"]["overall_score"]) for x in items])
        sec = _avg([float(x["telemetry"]["wall_seconds"]) for x in items])
        cost = _avg([float(x["telemetry"]["cost_usd"]) for x in items])
        lines.append(f"| `{ver}` | `{arm}` | `{model}` | {n} | {pr:.0f}% | {sc:.1f} | {sec:.1f}s | \\${cost:.4f} |")

    # Breakdown by Layer
    lines.extend(
        [
            "",
            "## Score Breakdown by Odoo Layer",
            "",
            "| Layer | Arm | Model | Pass@1 | Avg Score | Avg Secs |",
            "| :--- | :--- | :--- | ---: | ---: | ---: |",
        ]
    )
    by_layer: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_layer[(r["layer"], r["arm"], r["model"])].append(r)
    for (layer, arm, model), items in sorted(by_layer.items()):
        n = len(items)
        pr = 100.0 * sum(1 for x in items if x["grade"]["pass_at_1"]) / n
        sc = _avg([float(x["grade"]["overall_score"]) for x in items])
        sec = _avg([float(x["telemetry"]["wall_seconds"]) for x in items])
        lines.append(f"| `{layer}` | `{arm}` | `{model}` | {pr:.0f}% | {sc:.1f} | {sec:.1f}s |")

    # Per-task details
    lines.extend(
        [
            "",
            "## Per-Task Details",
            "",
            "| Task | Ver | Layer | Arm | Model | Pass | Score | Tests | Static | Secs | Cost | Notes |",
            "| :--- | :--- | :--- | :--- | :--- | :---: | ---: | :---: | ---: | ---: | ---: | :--- |",
        ]
    )
    for r in sorted(rows, key=lambda x: (x["task_id"], x["arm"], x["model"])):
        g = r["grade"]
        t = r["telemetry"]
        mark = "PASS" if g["pass_at_1"] else "FAIL"
        tests_str = f"{g['tests_passed']}/{g['tests_run']}"
        note = (t.get("error") or g.get("failure_summary") or "").replace("|", "/")[:90]
        lines.append(
            f"| `{r['task_id']}` | {r['version']} | {r['layer']} | `{r['arm']}` | `{r['model']}` | "
            f"**{mark}** | {g['overall_score']:.1f} | {tests_str} | {g['static_score'] * 100:.0f}% | "
            f"{t['wall_seconds']:.1f}s | \\${t['cost_usd']:.4f} | {note} |"
        )

    lines.append("")
    return "\n".join(lines)
