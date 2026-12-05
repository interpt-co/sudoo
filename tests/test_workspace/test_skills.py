"""Tests for the skills system — SkillStep, SkillDefinition, SkillInstance, SkillRegistry."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from sudoo.workspace.agent.skills import SkillDefinition, SkillInstance, SkillRegistry, SkillStep

# ─── Fixtures ────────────────────────────────────────────────────────────────


def _make_definition(name: str = "test-skill", step_count: int = 3) -> SkillDefinition:
    """Create a SkillDefinition with N steps for testing."""
    steps = [
        SkillStep(
            id=f"step-{i}",
            description=f"Step {i} description",
            hints=f"Hints for step {i}",
            expected_output=f"Output {i}",
            delegatable=True,
        )
        for i in range(1, step_count + 1)
    ]
    return SkillDefinition(
        name=name,
        description="A test skill",
        steps=steps,
        task_types=["test"],
        auto_activate=False,
    )


def _write_skill_yaml(path: Path, data: dict) -> Path:
    """Write a skill YAML file and return its path."""
    p = path / f"{data['name']}.yaml"
    with p.open("w") as f:
        yaml.dump(data, f)
    return p


# ─── SkillStep ────────────────────────────────────────────────────────────────


class TestSkillStep:
    def test_defaults(self):
        step = SkillStep(id="my-step", description="Do something")
        assert step.hints == ""
        assert step.expected_output == ""
        assert step.delegatable is True

    def test_all_fields(self):
        step = SkillStep(
            id="analyze",
            description="Analyze module",
            hints="Use analyze_module MCP tool",
            expected_output="Module structure",
            delegatable=False,
        )
        assert step.id == "analyze"
        assert step.delegatable is False


# ─── SkillInstance ────────────────────────────────────────────────────────────


class TestSkillInstance:
    def test_initial_state_all_pending(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        assert instance.current_step is None
        assert not instance.is_complete
        assert instance.findings == {}

    def test_activate_marks_first_step_in_progress(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        step = instance.activate()
        assert step.id == "step-1"
        assert instance.current_step is not None
        assert instance.current_step.id == "step-1"

    def test_activate_twice_returns_same_step(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        step1 = instance.activate()
        step2 = instance.activate()
        assert step1.id == step2.id

    def test_complete_marks_step_done(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1", findings={"result": "done"})
        assert instance.current_step is None  # step is complete, not in_progress

    def test_complete_stores_findings(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1", findings={"key": "value", "count": 42})
        assert instance.findings["step-1"] == {"key": "value", "count": 42}

    def test_complete_without_findings_is_allowed(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")  # no findings
        assert "step-1" not in instance.findings

    def test_complete_invalid_step_raises_key_error(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        with pytest.raises(KeyError, match="nonexistent"):
            instance.complete("nonexistent")

    def test_complete_not_in_progress_raises_value_error(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        with pytest.raises(ValueError, match="pending"):
            instance.complete("step-2")

    def test_next_advances_to_second_step(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        next_step = instance.next()
        assert next_step is not None
        assert next_step.id == "step-2"
        assert instance.current_step.id == "step-2"

    def test_next_while_in_progress_raises_value_error(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        instance.activate()
        with pytest.raises(ValueError, match="in_progress"):
            instance.next()

    def test_next_returns_none_when_all_complete(self):
        definition = _make_definition(step_count=2)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        instance.next()
        instance.complete("step-2")
        result = instance.next()
        assert result is None

    def test_is_complete_false_when_steps_remain(self):
        definition = _make_definition(step_count=2)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        assert not instance.is_complete

    def test_is_complete_true_when_all_done(self):
        definition = _make_definition(step_count=2)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        instance.next()
        instance.complete("step-2")
        assert instance.is_complete

    def test_activate_raises_when_complete(self):
        definition = _make_definition(step_count=1)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        with pytest.raises(RuntimeError, match="already complete"):
            instance.activate()

    def test_progress_pending(self):
        definition = _make_definition(step_count=3)
        instance = SkillInstance(definition)
        progress = instance.progress()
        assert "0/3 complete" in progress

    def test_progress_in_flight(self):
        definition = _make_definition(step_count=3)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        instance.next()
        progress = instance.progress()
        assert "1/3 complete" in progress
        assert "[✓ step-1]" in progress
        assert "[→ step-2]" in progress
        assert "[ ] step-3" in progress

    def test_progress_all_complete(self):
        definition = _make_definition(step_count=2)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1")
        instance.next()
        instance.complete("step-2")
        progress = instance.progress()
        assert "2/2 complete" in progress
        assert "[✓ step-1]" in progress
        assert "[✓ step-2]" in progress

    def test_to_dict_structure(self):
        definition = _make_definition(step_count=2)
        instance = SkillInstance(definition)
        instance.activate()
        instance.complete("step-1", findings={"data": 42})
        d = instance.to_dict()
        assert d["skill"] == "test-skill"
        assert not d["is_complete"]
        assert len(d["steps"]) == 2
        assert d["steps"][0]["id"] == "step-1"
        assert d["steps"][0]["status"] == "complete"
        assert d["steps"][0]["findings"] == {"data": 42}
        assert d["steps"][1]["status"] == "pending"

    def test_repr(self):
        definition = _make_definition()
        instance = SkillInstance(definition)
        r = repr(instance)
        assert "SkillInstance" in r
        assert "test-skill" in r

    def test_full_workflow_all_steps(self):
        """Walk through the full activate → complete → next cycle."""
        definition = _make_definition(step_count=3)
        instance = SkillInstance(definition)
        step = instance.activate()
        assert step.id == "step-1"
        instance.complete("step-1", findings={"a": 1})
        step = instance.next()
        assert step.id == "step-2"
        instance.complete("step-2", findings={"b": 2})
        step = instance.next()
        assert step.id == "step-3"
        instance.complete("step-3")
        assert instance.next() is None
        assert instance.is_complete
        assert instance.findings == {"step-1": {"a": 1}, "step-2": {"b": 2}}


# ─── SkillRegistry ────────────────────────────────────────────────────────────


class TestSkillRegistry:
    def test_empty_registry(self):
        registry = SkillRegistry()
        assert registry.list() == []
        assert registry.active is None

    def test_load_file_basic(self, tmp_path):
        data = {
            "name": "my-skill",
            "description": "A skill",
            "steps": [
                {"id": "step-a", "description": "Do A"},
                {"id": "step-b", "description": "Do B", "hints": "Some hints", "delegatable": False},
            ],
            "task_types": ["test"],
            "auto_activate": True,
        }
        p = _write_skill_yaml(tmp_path, data)
        registry = SkillRegistry()
        registry.load_file(p)
        assert "my-skill" in registry.list()
        definition = registry.get("my-skill")
        assert definition.name == "my-skill"
        assert len(definition.steps) == 2
        assert definition.steps[1].delegatable is False
        assert definition.task_types == ["test"]
        assert definition.auto_activate is True

    def test_load_directory_loads_all_yaml_files(self, tmp_path):
        for name in ("skill-a", "skill-b", "skill-c"):
            _write_skill_yaml(
                tmp_path,
                {
                    "name": name,
                    "description": f"Skill {name}",
                    "steps": [{"id": "s1", "description": "step"}],
                },
            )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        assert set(registry.list()) == {"skill-a", "skill-b", "skill-c"}

    def test_load_directory_missing_path_logs_warning(self, caplog):
        import logging

        registry = SkillRegistry()
        with caplog.at_level(logging.WARNING):
            registry.load_directory("/nonexistent/path/to/skills")
        assert "not found" in caplog.text

    def test_load_file_missing_name_raises(self, tmp_path):
        p = tmp_path / "bad.yaml"
        p.write_text("description: no name here\nsteps: [{id: s1, description: step}]\n")
        registry = SkillRegistry()
        with pytest.raises(ValueError, match="name"):
            registry.load_file(p)

    def test_load_file_missing_steps_raises(self, tmp_path):
        p = tmp_path / "bad.yaml"
        p.write_text("name: my-skill\ndescription: missing steps\n")
        registry = SkillRegistry()
        with pytest.raises(ValueError, match="steps"):
            registry.load_file(p)

    def test_load_file_step_missing_id_raises(self, tmp_path):
        p = tmp_path / "bad.yaml"
        p.write_text("name: my-skill\ndescription: d\nsteps:\n  - description: no id here\n")
        registry = SkillRegistry()
        with pytest.raises(ValueError, match="id"):
            registry.load_file(p)

    def test_load_file_invalid_yaml_raises(self, tmp_path):
        p = tmp_path / "bad.yaml"
        p.write_text("this: is: invalid: yaml: [\n")
        registry = SkillRegistry()
        with pytest.raises((yaml.YAMLError, ValueError)):
            registry.load_file(p)

    def test_get_unknown_raises_key_error(self):
        registry = SkillRegistry()
        with pytest.raises(KeyError, match="nonexistent"):
            registry.get("nonexistent")

    def test_activate_creates_instance_and_sets_active(self, tmp_path):
        data = {
            "name": "my-skill",
            "description": "A skill",
            "steps": [{"id": "s1", "description": "step"}],
        }
        _write_skill_yaml(tmp_path, data)
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        instance = registry.activate("my-skill")
        assert registry.active is instance
        assert instance.current_step is not None
        assert instance.current_step.id == "s1"

    def test_activate_replaces_previous_active(self, tmp_path):
        for name in ("skill-a", "skill-b"):
            _write_skill_yaml(
                tmp_path,
                {"name": name, "description": "d", "steps": [{"id": "s1", "description": "step"}]},
            )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        registry.activate("skill-a")
        registry.activate("skill-b")
        assert registry.active.definition.name == "skill-b"

    def test_for_task_type_returns_matching(self, tmp_path):
        _write_skill_yaml(
            tmp_path,
            {
                "name": "migrate-module",
                "description": "d",
                "task_types": ["migrate"],
                "steps": [{"id": "s", "description": "d"}],
            },
        )
        _write_skill_yaml(
            tmp_path,
            {
                "name": "analyze-module",
                "description": "d",
                "task_types": ["analyze"],
                "steps": [{"id": "s", "description": "d"}],
            },
        )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        migrate_skills = registry.for_task_type("migrate")
        assert len(migrate_skills) == 1
        assert migrate_skills[0].name == "migrate-module"
        analyze_skills = registry.for_task_type("analyze")
        assert len(analyze_skills) == 1

    def test_for_task_type_no_match_returns_empty(self, tmp_path):
        _write_skill_yaml(
            tmp_path,
            {
                "name": "my-skill",
                "description": "d",
                "task_types": ["migrate"],
                "steps": [{"id": "s", "description": "d"}],
            },
        )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        assert registry.for_task_type("nonexistent") == []

    def test_catalog_text_empty_registry(self):
        registry = SkillRegistry()
        assert registry.catalog_text() == ""

    def test_catalog_text_includes_all_skills(self, tmp_path):
        for name in ("migrate-module", "analyze-module"):
            _write_skill_yaml(
                tmp_path,
                {
                    "name": name,
                    "description": f"Description for {name}",
                    "steps": [{"id": "s1", "description": "step"}, {"id": "s2", "description": "step2"}],
                },
            )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        catalog = registry.catalog_text()
        assert "## Available Skills" in catalog
        assert "migrate-module" in catalog
        assert "analyze-module" in catalog
        assert "| 2 |" in catalog  # step count column

    def test_catalog_text_includes_repl_usage(self, tmp_path):
        _write_skill_yaml(
            tmp_path,
            {"name": "my-skill", "description": "d", "steps": [{"id": "s", "description": "d"}]},
        )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        catalog = registry.catalog_text()
        assert "skills.activate" in catalog
        assert "s.progress()" in catalog
        assert "s.complete(" in catalog

    def test_repr(self, tmp_path):
        _write_skill_yaml(
            tmp_path,
            {"name": "my-skill", "description": "d", "steps": [{"id": "s", "description": "d"}]},
        )
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        r = repr(registry)
        assert "SkillRegistry" in r
        assert "my-skill" in r


# ─── Real YAML files ──────────────────────────────────────────────────────────


class TestRealSkillFiles:
    """Verify that the bundled YAML skill files load correctly."""

    SKILLS_DIR = Path(__file__).parent.parent.parent / "sudoo" / "workspace" / "files" / "skills"

    @pytest.mark.parametrize(
        "filename,expected_name,min_steps",
        [
            ("migrate.yaml", "migrate-module", 8),
            ("analyze.yaml", "analyze-module", 5),
            ("scaffold.yaml", "scaffold-module", 6),
            ("fix.yaml", "fix-issue", 5),
            ("feature.yaml", "implement-feature", 6),
            ("test.yaml", "write-tests", 5),
        ],
    )
    def test_skill_file_loads(self, filename: str, expected_name: str, min_steps: int):
        registry = SkillRegistry()
        registry.load_file(self.SKILLS_DIR / filename)
        definition = registry.get(expected_name)
        assert definition.name == expected_name
        assert len(definition.steps) >= min_steps
        assert definition.description.strip()
        for step in definition.steps:
            assert step.id, f"Empty step id in {filename}"
            assert step.description, f"Empty step description in {filename}"

    def test_all_skills_have_auto_activate(self):
        """All bundled skills should have auto_activate: true."""
        registry = SkillRegistry()
        registry.load_directory(self.SKILLS_DIR)
        for name in registry.list():
            definition = registry.get(name)
            assert definition.auto_activate, f"Skill '{name}' should have auto_activate: true"

    def test_all_skills_have_task_types(self):
        """All bundled skills should have at least one task_type."""
        registry = SkillRegistry()
        registry.load_directory(self.SKILLS_DIR)
        for name in registry.list():
            definition = registry.get(name)
            assert definition.task_types, f"Skill '{name}' has no task_types"

    def test_all_steps_have_hints(self):
        """All bundled skill steps should have non-empty hints."""
        registry = SkillRegistry()
        registry.load_directory(self.SKILLS_DIR)
        for name in registry.list():
            definition = registry.get(name)
            for step in definition.steps:
                assert step.hints.strip(), f"Skill '{name}' step '{step.id}' has empty hints"

    def test_full_workflow_with_migrate_skill(self):
        """Walk through the full migrate skill lifecycle."""
        registry = SkillRegistry()
        registry.load_file(self.SKILLS_DIR / "migrate.yaml")
        instance = registry.activate("migrate-module")

        step_ids = [s.id for s in instance.definition.steps]
        assert "analyze-source" in step_ids
        assert "verify" in step_ids

        # Walk all steps
        current = instance.current_step
        while current is not None:
            instance.complete(current.id, findings={"step": current.id})
            current = instance.next()

        assert instance.is_complete
        assert len(instance.findings) == len(instance.definition.steps)

    def test_catalog_text_with_real_skills(self):
        """catalog_text should produce a valid markdown table with all 6 skills."""
        registry = SkillRegistry()
        registry.load_directory(self.SKILLS_DIR)
        catalog = registry.catalog_text()
        assert "## Available Skills" in catalog
        for name in (
            "migrate-module",
            "analyze-module",
            "scaffold-module",
            "fix-issue",
            "implement-feature",
            "write-tests",
        ):
            assert name in catalog
