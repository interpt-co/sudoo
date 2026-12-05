"""CLI entry point for the Sudoo MCP effectiveness benchmark harness."""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import logging
import shutil
import tempfile
import uuid
from pathlib import Path

from evals.config import RESULTS_DIR, SUPPORTED_EVAL_VERSIONS, TASKS_DIR
from evals.db import bootstrap_template, db_exists
from evals.grader import grade_workspace
from evals.report import load_results_jsonl, render_markdown_report
from evals.runners import get_runner
from evals.schema import DEFAULT_ARMS, EvalResult, EvalTask, discover_tasks

logger = logging.getLogger(__name__)


def _run_single(
    task: EvalTask,
    arm_name: str,
    provider: str,
    model: str,
    run_batch_dir: Path,
) -> EvalResult:
    arm = DEFAULT_ARMS[arm_name]
    runner = get_runner(provider)
    run_id = f"{task.id}__{arm_name}__{provider}_{model}__{uuid.uuid4().hex[:6]}"
    artifact_dir = run_batch_dir / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"sudoo_eval_{task.id}_") as tmp_dir:
        workspace_dir = Path(tmp_dir) / "workspace"
        if task.starter_dir.is_dir():
            shutil.copytree(task.starter_dir, workspace_dir)
        else:
            workspace_dir.mkdir(parents=True, exist_ok=True)

        transcript_path = artifact_dir / "transcript.jsonl"
        telemetry = runner.run(task, arm, model, workspace_dir, transcript_path)

        # Save agent output module snapshot for post-mortem inspection
        saved_ws = artifact_dir / "workspace"
        shutil.copytree(workspace_dir, saved_ws, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        grade = grade_workspace(task, workspace_dir)
        (artifact_dir / "odoo_grade.log").write_text(grade.odoo_log_tail, encoding="utf-8")

    result = EvalResult(
        run_id=run_id,
        timestamp=dt.datetime.now(dt.UTC).isoformat(),
        task_id=task.id,
        task_title=task.title,
        version=task.version,
        layer=task.layer,
        arm=arm_name,
        provider=provider,
        model=model,
        telemetry=telemetry,
        grade=grade,
        artifact_dir=str(artifact_dir),
    )
    (artifact_dir / "result.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    return result


def cmd_bootstrap(args: argparse.Namespace) -> int:
    versions = args.versions or list(SUPPORTED_EVAL_VERSIONS)
    for v in versions:
        rt = bootstrap_template(v, force=args.force)
        print(f"OK: template DB '{rt.template_db}' ready for Odoo {rt.version}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    tasks = discover_tasks(TASKS_DIR, versions=args.versions, layers=args.layers)
    print(f"Discovered {len(tasks)} benchmark tasks in {TASKS_DIR}:")
    for t in tasks:
        print(f"  - {t.id:<30} [{t.version}] [{t.layer:<18}] ({t.difficulty}) {t.title}")
    print("\nTemplate DB status:")
    for v in SUPPORTED_EVAL_VERSIONS:
        db = f"sudoo_eval_tpl_{v.replace('.', '_')}"
        print(f"  - Odoo {v}: {db} -> {'READY' if db_exists(db) else 'MISSING'}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    tasks = discover_tasks(
        TASKS_DIR,
        versions=args.versions,
        layers=args.layers,
        task_ids=args.tasks,
    )
    if not tasks:
        print("No matching tasks found.")
        return 1

    arms = args.arms or ["no_tools", "raw_source", "sudoo_v1"]
    for a in arms:
        if a not in DEFAULT_ARMS:
            print(f"Unknown arm '{a}'. Valid: {', '.join(sorted(DEFAULT_ARMS))}")
            return 1

    # Parse provider:model pairs, e.g. claude:haiku claude:sonnet
    model_specs: list[tuple[str, str]] = []
    for raw in args.models or ["claude:haiku"]:
        if ":" in raw:
            prov, mod = raw.split(":", 1)
        else:
            prov, mod = "claude", raw
        model_specs.append((prov.strip(), mod.strip()))

    # Ensure required template DBs exist
    needed_versions = sorted({t.version for t in tasks if t.grading_mode != "odoo_config"})
    for v in needed_versions:
        tpl_db = f"sudoo_eval_tpl_{v.replace('.', '_')}"
        if not db_exists(tpl_db):
            print(f"ERROR: Template DB '{tpl_db}' missing. Run: python -m evals bootstrap --versions {v}")
            return 1

    batch_id = args.name or dt.datetime.now(dt.UTC).strftime("eval_%Y%m%d_%H%M%S")
    batch_dir = RESULTS_DIR / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = batch_dir / "results.jsonl"
    report_path = batch_dir / "scorecard.md"

    jobs = [(task, arm_name, prov, mod) for task in tasks for arm_name in arms for (prov, mod) in model_specs]
    print(f"Running {len(jobs)} eval job(s) in batch '{batch_id}' (workers={args.workers})...")

    completed_rows: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        future_map = {
            pool.submit(_run_single, task, arm, prov, mod, batch_dir): (task.id, arm, prov, mod)
            for (task, arm, prov, mod) in jobs
        }
        for fut in concurrent.futures.as_completed(future_map):
            tid, arm, prov, mod = future_map[fut]
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001
                print(f"  [ERR ] {tid:<28} arm={arm:<10} {prov}:{mod:<16} unexpected worker error: {exc}")
                continue
            row = res.to_dict()
            completed_rows.append(row)
            with jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
            status = "PASS" if res.grade.pass_at_1 else "FAIL"
            print(
                f"  [{status}] {tid:<28} arm={arm:<10} {prov}:{mod:<16} "
                f"score={res.grade.overall_score:5.1f} tests={res.grade.tests_passed}/{res.grade.tests_run} "
                f"static={res.grade.static_score * 100:3.0f}% {res.telemetry.wall_seconds:5.1f}s "
                f"${res.telemetry.cost_usd:.4f} calls={res.telemetry.total_tool_calls} "
                f"(mcp={res.telemetry.mcp_calls}, raw={res.telemetry.raw_source_reads})"
            )

    md = render_markdown_report(completed_rows, title=f"Sudoo MCP Benchmark: {batch_id}")
    report_path.write_text(md, encoding="utf-8")
    print(f"\nSaved results to {jsonl_path}")
    print(f"Saved scorecard to {report_path}")
    return 0


def cmd_regrade(args: argparse.Namespace) -> int:
    """Re-grade saved workspaces from an existing batch without re-running LLMs."""
    batch_dir = Path(args.batch_dir).resolve()
    jsonl_path = batch_dir / "results.jsonl"
    rows = load_results_jsonl(jsonl_path)
    if not rows:
        print(f"No results found in {jsonl_path}")
        return 1

    tasks_by_id = {t.id: t for t in discover_tasks(TASKS_DIR)}
    filter_ids = set(args.tasks) if args.tasks else None
    updated_rows: list[dict] = []

    for row in rows:
        tid = row["task_id"]
        if filter_ids and tid not in filter_ids:
            updated_rows.append(row)
            continue
        task = tasks_by_id.get(tid)
        ws_dir = Path(row["artifact_dir"]) / "workspace"
        if task is None or not ws_dir.is_dir():
            updated_rows.append(row)
            continue
        grade = grade_workspace(task, ws_dir)
        from dataclasses import asdict

        row["grade"] = asdict(grade)
        (Path(row["artifact_dir"]) / "odoo_grade.log").write_text(grade.odoo_log_tail, encoding="utf-8")
        (Path(row["artifact_dir"]) / "result.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
        updated_rows.append(row)
        status = "PASS" if grade.pass_at_1 else "FAIL"
        print(
            f"  [REGRADED {status}] {tid:<28} arm={row['arm']:<10} {row['provider']}:{row['model']:<12} "
            f"score={grade.overall_score:5.1f} tests={grade.tests_passed}/{grade.tests_run} static={grade.static_score * 100:3.0f}%"
        )

    jsonl_path.write_text("\n".join(json.dumps(r) for r in updated_rows) + "\n", encoding="utf-8")
    md = render_markdown_report(updated_rows, title=f"Sudoo MCP Benchmark: {batch_dir.name}")
    (batch_dir / "scorecard.md").write_text(md, encoding="utf-8")
    print(f"Updated {jsonl_path} and {batch_dir / 'scorecard.md'}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    rows: list[dict] = []
    for p in args.files:
        rows.extend(load_results_jsonl(Path(p)))
    md = render_markdown_report(rows, title=args.title)
    if args.output:
        Path(args.output).write_text(md, encoding="utf-8")
        print(f"Wrote scorecard to {args.output}")
    else:
        print(md)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m evals", description="Sudoo MCP effectiveness benchmark harness")
    sub = parser.add_subparsers(dest="command", required=True)

    p_boot = sub.add_parser("bootstrap", help="Create PostgreSQL template DBs for Odoo versions")
    p_boot.add_argument("--versions", nargs="+", choices=SUPPORTED_EVAL_VERSIONS)
    p_boot.add_argument("--force", action="store_true")
    p_boot.set_defaults(func=cmd_bootstrap)

    p_list = sub.add_parser("list", help="List available benchmark tasks and DB status")
    p_list.add_argument("--versions", nargs="+")
    p_list.add_argument("--layers", nargs="+")
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="Run benchmark matrix")
    p_run.add_argument("--versions", nargs="+")
    p_run.add_argument("--layers", nargs="+")
    p_run.add_argument("--tasks", nargs="+")
    p_run.add_argument("--arms", nargs="+", choices=sorted(DEFAULT_ARMS))
    p_run.add_argument(
        "--models", nargs="+", help="provider:model pairs, e.g. claude:haiku claude:sonnet gemini:gemini-2.5-flash"
    )
    p_run.add_argument("--workers", type=int, default=2)
    p_run.add_argument("--name", default="")
    p_run.set_defaults(func=cmd_run)

    p_regrade = sub.add_parser("regrade", help="Re-grade saved workspaces in a batch dir without re-running LLMs")
    p_regrade.add_argument("batch_dir", help="Path to evals/results/<batch_id>")
    p_regrade.add_argument("--tasks", nargs="+", help="Optional subset of task IDs to re-grade")
    p_regrade.set_defaults(func=cmd_regrade)

    p_rep = sub.add_parser("report", help="Merge and render markdown scorecard from results.jsonl files")
    p_rep.add_argument("files", nargs="+")
    p_rep.add_argument("--title", default="Sudoo MCP Effectiveness Scorecard")
    p_rep.add_argument("--output", default="")
    p_rep.set_defaults(func=cmd_report)

    args = parser.parse_args(argv)
    return int(args.func(args))
