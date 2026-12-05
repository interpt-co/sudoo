"""Deterministic 3-layer grader: static/best-practice rubric + real Odoo install + hidden tests."""

from __future__ import annotations

import ast
import configparser
import csv
import importlib.util
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from lxml import etree

from evals.config import UPGRADE_UTIL_PATH, find_free_port
from evals.db import clone_template_db, drop_db
from evals.schema import EvalTask, GradeResult, StaticCheck, StaticCheckResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Static & Best-Practice Rubric Evaluator
# ---------------------------------------------------------------------------


def _resolve_targets(root: Path, pattern: str) -> list[Path]:
    if not pattern:
        return [root]
    if any(ch in pattern for ch in "*?["):
        return sorted(p for p in root.glob(pattern) if p.is_file())
    p = root / pattern
    return [p] if p.exists() else []


def _evaluate_static_check(module_root: Path, workspace_dir: Path, check: StaticCheck) -> StaticCheckResult:
    base = workspace_dir if check.params.get("workspace_relative") else module_root
    targets = _resolve_targets(base, check.path)

    if check.kind == "file_exists":
        ok = len(targets) > 0
        return StaticCheckResult(check.id, check.description, ok, check.weight, "" if ok else f"Missing {check.path}")

    if check.kind == "regex_present":
        if not targets:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"No files matched {check.path}")
        flags = re.MULTILINE | (re.IGNORECASE if check.params.get("ignore_case") else 0)
        for t in targets:
            if re.search(check.pattern, t.read_text(encoding="utf-8", errors="replace"), flags):
                return StaticCheckResult(check.id, check.description, True, check.weight, f"Matched in {t.name}")
        return StaticCheckResult(
            check.id, check.description, False, check.weight, f"Pattern not found: {check.pattern}"
        )

    if check.kind == "regex_absent":
        flags = re.MULTILINE | (re.IGNORECASE if check.params.get("ignore_case") else 0)
        for t in targets:
            if re.search(check.pattern, t.read_text(encoding="utf-8", errors="replace"), flags):
                return StaticCheckResult(
                    check.id, check.description, False, check.weight, f"Forbidden pattern matched in {t.name}"
                )
        return StaticCheckResult(check.id, check.description, True, check.weight, "Clean")

    if check.kind == "xml_valid":
        if not targets:
            return StaticCheckResult(
                check.id, check.description, False, check.weight, f"No XML files matched {check.path}"
            )
        for t in targets:
            try:
                etree.parse(str(t))
            except etree.XMLSyntaxError as exc:
                return StaticCheckResult(check.id, check.description, False, check.weight, f"{t.name}: {exc}")
        return StaticCheckResult(check.id, check.description, True, check.weight, f"{len(targets)} XML file(s) valid")

    if check.kind in ("xml_xpath_present", "xml_xpath_absent"):
        if not targets:
            ok = check.kind == "xml_xpath_absent"
            return StaticCheckResult(
                check.id, check.description, ok, check.weight, f"No XML files matched {check.path}"
            )
        found_in: str | None = None
        for t in targets:
            try:
                tree = etree.parse(str(t))
                matches = tree.xpath(check.pattern)
                if matches:
                    found_in = t.name
                    break
            except Exception as exc:
                return StaticCheckResult(
                    check.id, check.description, False, check.weight, f"XPath error in {t.name}: {exc}"
                )
        ok = (found_in is not None) if check.kind == "xml_xpath_present" else (found_in is None)
        detail = f"Found in {found_in}" if found_in else f"XPath not matched: {check.pattern}"
        return StaticCheckResult(check.id, check.description, ok, check.weight, detail)

    if check.kind == "python_ast_valid":
        if not targets:
            return StaticCheckResult(
                check.id, check.description, False, check.weight, f"No Python files matched {check.path}"
            )
        for t in targets:
            try:
                ast.parse(t.read_text(encoding="utf-8", errors="replace"), filename=str(t))
            except SyntaxError as exc:
                return StaticCheckResult(
                    check.id, check.description, False, check.weight, f"SyntaxError in {t.name}: {exc}"
                )
        return StaticCheckResult(
            check.id, check.description, True, check.weight, f"{len(targets)} Python file(s) parsed"
        )

    if check.kind == "csv_has_row":
        if not targets:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"Missing CSV {check.path}")
        match_cols: dict[str, str] = check.params.get("columns", {})
        for t in targets:
            with t.open(encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if all(str(row.get(k, "")).strip() == str(v).strip() for k, v in match_cols.items()):
                        return StaticCheckResult(
                            check.id, check.description, True, check.weight, f"Matched row in {t.name}"
                        )
        return StaticCheckResult(
            check.id, check.description, False, check.weight, f"No matching CSV row for {match_cols}"
        )

    if check.kind == "manifest_check":
        mpath = module_root / "__manifest__.py"
        if not mpath.is_file():
            return StaticCheckResult(check.id, check.description, False, check.weight, "Missing __manifest__.py")
        try:
            manifest = ast.literal_eval(mpath.read_text(encoding="utf-8"))
        except Exception as exc:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"Invalid manifest: {exc}")
        if not isinstance(manifest, dict):
            return StaticCheckResult(check.id, check.description, False, check.weight, "Manifest is not a dict")
        req_dep = check.params.get("depends")
        if req_dep and req_dep not in (manifest.get("depends") or []):
            return StaticCheckResult(
                check.id, check.description, False, check.weight, f"Missing dependency '{req_dep}'"
            )
        asset_bundle = check.params.get("asset_bundle")
        if asset_bundle:
            assets = manifest.get("assets") or {}
            entries = assets.get(asset_bundle) or []
            if not entries:
                return StaticCheckResult(
                    check.id, check.description, False, check.weight, f"Missing asset bundle '{asset_bundle}'"
                )
            substr = check.params.get("asset_contains")
            if substr and not any(substr in str(e) for e in entries):
                return StaticCheckResult(
                    check.id,
                    check.description,
                    False,
                    check.weight,
                    f"Bundle '{asset_bundle}' missing entry containing '{substr}'",
                )
        data_substr = check.params.get("data_contains")
        if data_substr and not any(data_substr in str(e) for e in (manifest.get("data") or [])):
            return StaticCheckResult(
                check.id, check.description, False, check.weight, f"Manifest data missing '{data_substr}'"
            )
        return StaticCheckResult(check.id, check.description, True, check.weight, "Manifest check passed")

    if check.kind == "odoo_conf":
        if not targets:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"Missing conf {check.path}")
        cp = configparser.ConfigParser()
        try:
            cp.read(str(targets[0]), encoding="utf-8")
        except Exception as exc:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"Invalid INI: {exc}")
        if "options" not in cp:
            return StaticCheckResult(check.id, check.description, False, check.weight, "Missing [options] section")
        opts = cp["options"]
        key = str(check.params.get("key", ""))
        if key not in opts:
            return StaticCheckResult(check.id, check.description, False, check.weight, f"Missing option '{key}'")
        raw_val = opts[key].strip()
        if "equals" in check.params:
            ok = raw_val.lower() == str(check.params["equals"]).lower()
            return StaticCheckResult(check.id, check.description, ok, check.weight, f"{key}={raw_val}")
        if "min" in check.params or "max" in check.params:
            try:
                num = float(raw_val)
            except ValueError:
                return StaticCheckResult(
                    check.id, check.description, False, check.weight, f"{key}={raw_val} not numeric"
                )
            lo = float(check.params.get("min", "-inf"))
            hi = float(check.params.get("max", "inf"))
            ok = lo <= num <= hi
            return StaticCheckResult(
                check.id, check.description, ok, check.weight, f"{key}={raw_val} (expected {lo}..{hi})"
            )
        return StaticCheckResult(check.id, check.description, True, check.weight, f"{key}={raw_val}")

    return StaticCheckResult(check.id, check.description, False, check.weight, f"Unknown check kind: {check.kind}")


def run_static_rubric(task: EvalTask, workspace_dir: Path) -> tuple[float, list[StaticCheckResult]]:
    module_root = workspace_dir / task.module_name
    results: list[StaticCheckResult] = []
    for check in task.static_checks:
        results.append(_evaluate_static_check(module_root, workspace_dir, check))
    if not results:
        return 1.0, []
    total_weight = sum(r.weight for r in results) or 1.0
    earned = sum(r.weight for r in results if r.passed)
    return round(earned / total_weight, 4), results


# ---------------------------------------------------------------------------
# Real Odoo Runtime & Hidden Test Grader
# ---------------------------------------------------------------------------


_RE_ODOO_TEST_SUMMARY = re.compile(r"(\d+)\s+failed,\s+(\d+)\s+error\(s\)\s+of\s+(\d+)\s+tests")
_RE_UNITTEST_RAN = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+[\d.]+s")
_RE_DEPRECATION = re.compile(
    r"(DeprecationWarning|is deprecated|since\s+1[789]\.0|since\s+20\.0)",
    re.IGNORECASE,
)


def _inject_hidden_tests(grading_module: Path, hidden_tests_dir: Path) -> list[str]:
    """Copy hidden grader test files into the grading copy of the module."""
    if not hidden_tests_dir.is_dir():
        return []
    tests_dir = grading_module / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    init_py = tests_dir / "__init__.py"
    existing_init = init_py.read_text(encoding="utf-8") if init_py.is_file() else ""

    injected_modules: list[str] = []
    for tf in sorted(hidden_tests_dir.glob("test_*.py")):
        shutil.copy2(tf, tests_dir / tf.name)
        mod_stem = tf.stem
        injected_modules.append(mod_stem)
        import_line = f"from . import {mod_stem}"
        if import_line not in existing_init:
            existing_init = (existing_init.rstrip() + "\n" + import_line + "\n").lstrip("\n")

    init_py.write_text(existing_init, encoding="utf-8")
    return injected_modules


def _parse_odoo_log(log_text: str) -> dict[str, Any]:
    """Extract install status, test counts, and deprecation warnings from Odoo output."""
    tests_run = 0
    tests_failed = 0
    tests_errored = 0

    # Odoo prints summary lines like: "0 failed, 0 error(s) of 5 tests when loading database ..."
    summaries = _RE_ODOO_TEST_SUMMARY.findall(log_text)
    if summaries:
        f, e, total = summaries[-1]
        tests_failed = int(f)
        tests_errored = int(e)
        tests_run = int(total)
    else:
        ran = _RE_UNITTEST_RAN.findall(log_text)
        if ran:
            tests_run = sum(int(x) for x in ran)
        tests_failed = len(re.findall(r"^FAIL:", log_text, re.MULTILINE))
        tests_errored = len(re.findall(r"^ERROR:", log_text, re.MULTILINE))

    tests_passed = max(0, tests_run - tests_failed - tests_errored)

    deprecations: list[str] = []
    for line in log_text.splitlines():
        if (
            _RE_DEPRECATION.search(line)
            and "sudoo_eval" in line
            or ("WARNING" in line and _RE_DEPRECATION.search(line))
        ):
            clean = line.strip()[:220]
            if clean not in deprecations:
                deprecations.append(clean)

    # Detect install / registry / module load errors
    install_failed_markers = (
        "Failed to initialize database",
        "CRITICAL",
        "ModuleNotFoundError",
        "ParseError",
        "KeyError:",
        "ValueError:",
        "AttributeError:",
        "ImportError:",
        "AssertionError: Element",
        "External ID not found",
        "Invalid field",
        "does not exist",
    )
    has_load_error = (
        "Failed to initialize database" in log_text
        or "odoo.modules.loading: Transient module states were reset" in log_text
    )
    if "odoo.modules.registry: Registry loaded" not in log_text and "Modules loaded." not in log_text:
        has_load_error = True

    return {
        "has_load_error": has_load_error,
        "tests_run": tests_run,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_errored": tests_errored,
        "deprecations": deprecations[:10],
        "markers_seen": [m for m in install_failed_markers if m in log_text][:5],
    }


def _run_migration_hook(hook_path: Path, db_name: str, module_root: Path, version: str) -> tuple[bool, str]:
    """Execute optional pre_setup.py or custom migration verifier script."""
    if not hook_path.is_file():
        return True, ""
    spec = importlib.util.spec_from_file_location("eval_migration_hook", str(hook_path))
    if spec is None or spec.loader is None:
        return False, f"Could not load hook {hook_path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if hasattr(mod, "run"):
        return mod.run(db_name=db_name, module_root=module_root, version=version, upgrade_util_path=UPGRADE_UTIL_PATH)
    return True, ""


def grade_workspace(task: EvalTask, workspace_dir: Path) -> GradeResult:
    """Grade an agent's workspace output against static rubric + real Odoo runtime."""
    grade = GradeResult()
    static_score, static_results = run_static_rubric(task, workspace_dir)
    grade.static_score = static_score
    grade.static_results = static_results

    if task.grading_mode == "odoo_config":
        # Pure config/deployment task without module install
        grade.install_ok = True
        grade.tests_run = len(static_results)
        grade.tests_passed = sum(1 for r in static_results if r.passed)
        grade.tests_failed = grade.tests_run - grade.tests_passed
        grade.test_pass_rate = static_score
        grade.overall_score = round(static_score * 100.0, 1)
        grade.pass_at_1 = static_score >= 0.99
        if not grade.pass_at_1:
            failed = [f"{r.id}: {r.detail}" for r in static_results if not r.passed]
            grade.failure_summary = "; ".join(failed[:5])
        return grade

    module_src = workspace_dir / task.module_name
    if not module_src.is_dir() or not (module_src / "__manifest__.py").is_file():
        grade.failure_summary = f"Module '{task.module_name}' missing __manifest__.py"
        grade.overall_score = round(static_score * 25.0, 1)
        return grade

    temp_db = f"sudoo_eval_run_{uuid.uuid4().hex[:10]}"
    rt = None
    with tempfile.TemporaryDirectory(prefix="sudoo_grade_") as tmp_addons:
        grading_addons = Path(tmp_addons)
        grading_module = grading_addons / task.module_name
        shutil.copytree(module_src, grading_module)
        _inject_hidden_tests(grading_module, task.hidden_tests_dir)

        try:
            rt = clone_template_db(task.version, temp_db)

            # Optional pre-setup hook for migration tasks (seeds old schema/data & runs pre-migrate)
            if task.grading_mode == "odoo_migration":
                pre_hook = task.hidden_tests_dir / "migration_setup.py"
                ok, msg = _run_migration_hook(pre_hook, temp_db, grading_module, task.version)
                if not ok:
                    grade.failure_summary = f"Migration pre-hook failed: {msg}"
                    grade.overall_score = round(static_score * 25.0, 1)
                    return grade

            http_port = find_free_port()
            gevent_port = find_free_port()
            addons_path = f"{rt.addons_path_arg},{grading_addons}"

            cmd = [
                str(rt.python_bin),
                str(rt.odoo_bin),
                "-d",
                temp_db,
                f"--data-dir={rt.data_dir}",
                f"--addons-path={addons_path}",
                "-i",
                task.module_name,
                "--test-tags",
                f"/{task.module_name}",
                "--stop-after-init",
                "--without-demo=all",
                f"--http-port={http_port}",
                f"--gevent-port={gevent_port}",
                "--log-level=test",
            ]

            env = os.environ.copy()
            if UPGRADE_UTIL_PATH.is_dir():
                prev_pp = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = f"{UPGRADE_UTIL_PATH}:{prev_pp}" if prev_pp else str(UPGRADE_UTIL_PATH)

            proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=240)
            full_log = (proc.stdout or "") + "\n" + (proc.stderr or "")
            grade.odoo_log_tail = full_log[-4000:]

            parsed = _parse_odoo_log(full_log)
            grade.tests_run = parsed["tests_run"]
            grade.tests_passed = parsed["tests_passed"]
            grade.tests_failed = parsed["tests_failed"]
            grade.tests_errored = parsed["tests_errored"]
            grade.deprecation_warnings = parsed["deprecations"]

            # Install succeeded if registry loaded and exit code is 0 (or tests actually ran)
            grade.install_ok = (not parsed["has_load_error"]) and (proc.returncode == 0 or grade.tests_run > 0)

            # Optional post-migration verification hook
            if grade.install_ok and task.grading_mode == "odoo_migration":
                post_hook = task.hidden_tests_dir / "migration_verify.py"
                ok, msg = _run_migration_hook(post_hook, temp_db, grading_module, task.version)
                if not ok:
                    grade.tests_failed += 1
                    grade.tests_run = max(grade.tests_run, 1)
                    grade.failure_summary = f"Migration post-verify failed: {msg}"

            if grade.tests_run > 0:
                grade.test_pass_rate = round(grade.tests_passed / grade.tests_run, 4)
            else:
                grade.test_pass_rate = 0.0

            # Compute composite 0-100 score: 30% install + 45% hidden tests + 25% static rubric
            if not grade.install_ok:
                grade.overall_score = round(static_score * 25.0, 1)
            else:
                depr_penalty = min(10.0, len(grade.deprecation_warnings) * 2.5)
                raw_score = 30.0 + (grade.test_pass_rate * 45.0) + (static_score * 25.0) - depr_penalty
                grade.overall_score = round(max(0.0, min(100.0, raw_score)), 1)

            grade.pass_at_1 = (
                grade.install_ok
                and grade.tests_run >= task.expected_min_tests
                and grade.tests_failed == 0
                and grade.tests_errored == 0
                and static_score >= 0.8
            )

            if not grade.pass_at_1 and not grade.failure_summary:
                reasons: list[str] = []
                if not grade.install_ok:
                    reasons.append(f"Odoo install failed (rc={proc.returncode})")
                if grade.tests_run < task.expected_min_tests:
                    reasons.append(f"Expected >={task.expected_min_tests} tests, ran {grade.tests_run}")
                if grade.tests_failed or grade.tests_errored:
                    reasons.append(f"{grade.tests_failed} failed, {grade.tests_errored} errored of {grade.tests_run}")
                if static_score < 0.8:
                    failed_s = [r.id for r in static_results if not r.passed]
                    reasons.append(f"Static checks failed: {', '.join(failed_s[:5])}")
                grade.failure_summary = "; ".join(reasons)

        except subprocess.TimeoutExpired:
            grade.failure_summary = "Odoo grading timed out after 240s"
            grade.overall_score = round(static_score * 25.0, 1)
        except Exception as exc:
            grade.failure_summary = f"Grader exception: {exc}"
            grade.overall_score = round(static_score * 25.0, 1)
        finally:
            if rt is not None:
                drop_db(temp_db, rt.data_dir)
            else:
                drop_db(temp_db)

    return grade
