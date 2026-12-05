"""Data models for Sudoo MCP evaluation tasks, arms, telemetry, and grading."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class StaticCheck:
    """A single deterministic static or best-practice rubric check."""

    id: str
    description: str
    kind: str  # file_exists, regex_present, regex_absent, xml_valid, xml_xpath_present, xml_xpath_absent, python_ast, csv_has_row, manifest_dep, manifest_asset, odoo_conf
    weight: float = 1.0
    path: str = ""
    pattern: str = ""
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvalTask:
    """Definition of one Odoo coding benchmark task."""

    id: str
    title: str
    version: str
    layer: str  # orm, views, owl_js, security, reports_cron, migrations, tests, performance_deploy
    difficulty: str
    module_name: str
    prompt: str
    task_dir: Path
    depends: list[str] = field(default_factory=list)
    grading_mode: str = "odoo_module"  # odoo_module, odoo_migration, odoo_config
    gotchas_tested: list[str] = field(default_factory=list)
    static_checks: list[StaticCheck] = field(default_factory=list)
    max_turns: int = 20
    timeout_seconds: int = 300
    expected_min_tests: int = 1

    @property
    def starter_dir(self) -> Path:
        return self.task_dir / "starter"

    @property
    def hidden_tests_dir(self) -> Path:
        return self.task_dir / "hidden_tests"

    @classmethod
    def from_dir(cls, task_dir: Path) -> EvalTask:
        spec_path = task_dir / "task.yaml"
        raw = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        checks = [StaticCheck(**c) for c in raw.get("static_checks", [])]
        return cls(
            id=str(raw["id"]),
            title=str(raw["title"]),
            version=str(raw["version"]),
            layer=str(raw["layer"]),
            difficulty=str(raw.get("difficulty", "medium")),
            module_name=str(raw["module_name"]),
            prompt=str(raw["prompt"]).strip(),
            task_dir=task_dir,
            depends=list(raw.get("depends", [])),
            grading_mode=str(raw.get("grading_mode", "odoo_module")),
            gotchas_tested=list(raw.get("gotchas_tested", [])),
            static_checks=checks,
            max_turns=int(raw.get("max_turns", 20)),
            timeout_seconds=int(raw.get("timeout_seconds", 300)),
            expected_min_tests=int(raw.get("expected_min_tests", 1)),
        )


@dataclass(frozen=True)
class ArmConfig:
    """Experimental condition under test."""

    name: str
    description: str
    allow_raw_source: bool = False
    mcp_profile: str | None = None
    mcp_cache_dir: str | None = None
    extra_instructions: str = ""


DEFAULT_ARMS: dict[str, ArmConfig] = {
    "no_tools": ArmConfig(
        name="no_tools",
        description="Baseline: workspace files only, no MCP, no Odoo source tree.",
        allow_raw_source=False,
        mcp_profile=None,
    ),
    "raw_source": ArmConfig(
        name="raw_source",
        description="Workspace + direct read/grep access to ~/work/src/odoo/<version>.",
        allow_raw_source=True,
        mcp_profile=None,
    ),
    "sudoo_v1": ArmConfig(
        name="sudoo_v1",
        description="Workspace + legacy sudoo-mcp (intelligence profile, JSON/v2 snapshots).",
        allow_raw_source=False,
        mcp_profile="intelligence",
    ),
    "sudoo_v2": ArmConfig(
        name="sudoo_v2",
        description="Workspace + redesigned sudoo-mcp v2 (12 tools, SQLite v4 + gotchas).",
        allow_raw_source=False,
        mcp_profile="v2",
    ),
}


@dataclass
class RunTelemetry:
    """Execution telemetry captured from the agent CLI."""

    provider: str
    model: str
    arm: str
    task_id: str
    version: str
    layer: str
    wall_seconds: float = 0.0
    api_ms: int = 0
    num_turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    tool_calls: dict[str, int] = field(default_factory=dict)
    total_tool_calls: int = 0
    raw_source_reads: int = 0
    mcp_calls: int = 0
    mcp_connected: bool = False
    error: str | None = None


@dataclass
class StaticCheckResult:
    """Outcome of a single static/rubric check."""

    id: str
    description: str
    passed: bool
    weight: float
    detail: str = ""


@dataclass
class GradeResult:
    """Deterministic grading outcome for a single agent run."""

    install_ok: bool = False
    tests_run: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    tests_errored: int = 0
    test_pass_rate: float = 0.0
    deprecation_warnings: list[str] = field(default_factory=list)
    static_score: float = 0.0
    static_results: list[StaticCheckResult] = field(default_factory=list)
    overall_score: float = 0.0
    pass_at_1: bool = False
    failure_summary: str = ""
    odoo_log_tail: str = ""


@dataclass
class EvalResult:
    """Complete record for one (task, arm, provider, model) evaluation run."""

    run_id: str
    timestamp: str
    task_id: str
    task_title: str
    version: str
    layer: str
    arm: str
    provider: str
    model: str
    telemetry: RunTelemetry
    grade: GradeResult
    artifact_dir: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def discover_tasks(
    tasks_dir: Path,
    *,
    versions: list[str] | None = None,
    layers: list[str] | None = None,
    task_ids: list[str] | None = None,
) -> list[EvalTask]:
    """Load and filter EvalTask definitions from evals/tasks/*."""
    tasks: list[EvalTask] = []
    if not tasks_dir.is_dir():
        return tasks

    for entry in sorted(tasks_dir.iterdir()):
        if not entry.is_dir() or not (entry / "task.yaml").is_file():
            continue
        task = EvalTask.from_dir(entry)
        if versions and task.version not in versions:
            continue
        if layers and task.layer not in layers:
            continue
        if task_ids and task.id not in task_ids:
            continue
        tasks.append(task)
    return tasks
