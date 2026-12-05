"""Skills system — structured workflow definitions for the Sudoo workspace agent.

Skills provide step-by-step guidance for common Odoo development tasks (migrate,
analyze, scaffold, fix, feature, test). The SkillRegistry loads definitions from
YAML files and tracks the currently active skill instance.

Usage in the shared REPL::

    skills.list()                         # List available skill names
    s = skills.activate("migrate-module") # Activate and start the skill
    s.current_step                        # SkillStep for the current step
    s.progress()                          # Human-readable progress string
    s.complete("analyze-source", {...})   # Mark a step done with optional findings
    s.next()                              # Advance to the next pending step
    s.findings                            # All accumulated findings by step_id
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ─── Data types ──────────────────────────────────────────────────────────────


@dataclass
class SkillStep:
    """A single step within a skill workflow."""

    id: str
    description: str
    hints: str = ""
    expected_output: str = ""
    delegatable: bool = True


@dataclass
class SkillDefinition:
    """Immutable definition of a skill loaded from a YAML file."""

    name: str
    description: str
    steps: list[SkillStep]
    task_types: list[str] = field(default_factory=list)
    auto_activate: bool = False


# ─── SkillInstance ────────────────────────────────────────────────────────────


class SkillInstance:
    """Active skill tracking progress and findings across steps.

    States per step: "pending" → "in_progress" → "complete".
    Only one step can be in_progress at a time.
    """

    _PENDING = "pending"
    _IN_PROGRESS = "in_progress"
    _COMPLETE = "complete"

    def __init__(self, definition: SkillDefinition) -> None:
        self.definition = definition
        self._step_status: dict[str, str] = {s.id: self._PENDING for s in definition.steps}
        self._findings: dict[str, Any] = {}
        self._current_step_idx: int = 0

    @property
    def current_step(self) -> SkillStep | None:
        """Return the step currently in_progress, or None if skill is not started/complete."""
        if self._current_step_idx >= len(self.definition.steps):
            return None
        step = self.definition.steps[self._current_step_idx]
        if self._step_status.get(step.id) == self._IN_PROGRESS:
            return step
        return None

    def activate(self) -> SkillStep:
        """Mark the first step as in_progress and return it.

        If the skill was already activated, returns the current in_progress step.
        Raises RuntimeError if the skill is already complete.
        """
        if self.is_complete:
            raise RuntimeError(f"Skill '{self.definition.name}' is already complete.")

        # If already in_progress, return current step
        current = self.current_step
        if current is not None:
            return current

        # Find first pending step and activate it
        for i, step in enumerate(self.definition.steps):
            if self._step_status[step.id] == self._PENDING:
                self._current_step_idx = i
                self._step_status[step.id] = self._IN_PROGRESS
                return step

        raise RuntimeError(f"Skill '{self.definition.name}': no pending steps found.")

    def complete(self, step_id: str, findings: dict | None = None) -> None:
        """Mark a step as complete and store optional findings.

        Args:
            step_id: The id of the step to complete.
            findings: Optional dict of findings to store for this step.

        Raises:
            KeyError: If step_id is not a valid step.
            ValueError: If step_id is not currently in_progress.
        """
        if step_id not in self._step_status:
            valid = [s.id for s in self.definition.steps]
            raise KeyError(f"Unknown step '{step_id}'. Valid steps: {valid}")

        if self._step_status[step_id] != self._IN_PROGRESS:
            current_status = self._step_status[step_id]
            raise ValueError(f"Step '{step_id}' is '{current_status}', not 'in_progress'.")

        self._step_status[step_id] = self._COMPLETE
        if findings:
            self._findings[step_id] = findings

    def next(self) -> SkillStep | None:
        """Advance to the next pending step and return it, or None if complete.

        This marks the next step as in_progress. The current step must be
        complete before calling next(), otherwise raises ValueError.
        """
        # Ensure current step is complete before advancing
        if self._current_step_idx < len(self.definition.steps):
            current = self.definition.steps[self._current_step_idx]
            if self._step_status[current.id] == self._IN_PROGRESS:
                raise ValueError(
                    f"Step '{current.id}' is still in_progress. Call complete() before advancing to next()."
                )

        # Find next pending step
        for i in range(self._current_step_idx + 1, len(self.definition.steps)):
            step = self.definition.steps[i]
            if self._step_status[step.id] == self._PENDING:
                self._current_step_idx = i
                self._step_status[step.id] = self._IN_PROGRESS
                return step

        return None  # All steps complete

    def progress(self) -> str:
        """Return a human-readable progress string.

        Example: "2/5 complete: [✓ analyze-source] [→ diff-versions] [ ] fix-python ..."
        """
        complete_count = sum(1 for s in self._step_status.values() if s == self._COMPLETE)
        total = len(self.definition.steps)

        step_parts = []
        for step in self.definition.steps:
            status = self._step_status[step.id]
            if status == self._COMPLETE:
                step_parts.append(f"[✓ {step.id}]")
            elif status == self._IN_PROGRESS:
                step_parts.append(f"[→ {step.id}]")
            else:
                step_parts.append(f"[ ] {step.id}")

        steps_str = " ".join(step_parts)
        return f"{complete_count}/{total} complete: {steps_str}"

    @property
    def findings(self) -> dict[str, Any]:
        """All accumulated findings by step_id."""
        return dict(self._findings)

    @property
    def is_complete(self) -> bool:
        """True if all steps are marked complete."""
        return all(s == self._COMPLETE for s in self._step_status.values())

    def to_dict(self) -> dict:
        """Return a serializable representation of the skill instance state."""
        return {
            "skill": self.definition.name,
            "is_complete": self.is_complete,
            "progress": self.progress(),
            "steps": [
                {
                    "id": step.id,
                    "description": step.description,
                    "status": self._step_status[step.id],
                    "findings": self._findings.get(step.id),
                }
                for step in self.definition.steps
            ],
        }

    def __repr__(self) -> str:
        return f"<SkillInstance name={self.definition.name!r} {self.progress()}>"


# ─── SkillRegistry ────────────────────────────────────────────────────────────


class SkillRegistry:
    """Load and manage skill definitions from YAML files.

    Supports loading from a directory (all *.yaml files) or a single file.
    Tracks the currently active SkillInstance.
    """

    def __init__(self) -> None:
        self._skills: dict[str, SkillDefinition] = {}
        self._active: SkillInstance | None = None

    def load_directory(self, path: str | Path) -> None:
        """Load all YAML skill definition files from a directory.

        Args:
            path: Directory containing *.yaml skill definition files.
        """
        p = Path(path)
        if not p.is_dir():
            logger.warning("Skills directory not found: %s", path)
            return
        for yaml_file in sorted(p.glob("*.yaml")):
            self.load_file(yaml_file)

    def load_file(self, path: str | Path) -> None:
        """Load a single YAML skill definition file.

        Args:
            path: Path to a YAML skill definition file.

        Raises:
            ValueError: If the YAML is missing required fields.
        """
        import yaml

        p = Path(path)
        try:
            with p.open() as f:
                data = yaml.safe_load(f)
        except Exception as exc:
            logger.error("Failed to load skill file %s: %s", path, exc)
            raise

        if not isinstance(data, dict):
            raise ValueError(f"Skill file {path}: expected a YAML mapping, got {type(data).__name__}")

        for required in ("name", "description", "steps"):
            if required not in data:
                raise ValueError(f"Skill file {path}: missing required field '{required}'")

        steps_raw = data.get("steps", [])
        if not isinstance(steps_raw, list):
            raise ValueError(f"Skill file {path}: 'steps' must be a list")

        steps: list[SkillStep] = []
        for i, step_data in enumerate(steps_raw):
            if not isinstance(step_data, dict):
                raise ValueError(f"Skill file {path}: step {i} must be a mapping")
            if "id" not in step_data or "description" not in step_data:
                raise ValueError(f"Skill file {path}: step {i} missing 'id' or 'description'")
            steps.append(
                SkillStep(
                    id=str(step_data["id"]),
                    description=str(step_data["description"]),
                    hints=str(step_data.get("hints", "")),
                    expected_output=str(step_data.get("expected_output", "")),
                    delegatable=bool(step_data.get("delegatable", True)),
                )
            )

        definition = SkillDefinition(
            name=str(data["name"]),
            description=str(data["description"]),
            steps=steps,
            task_types=[str(t) for t in data.get("task_types", [])],
            auto_activate=bool(data.get("auto_activate", False)),
        )
        self._skills[definition.name] = definition
        logger.debug("Loaded skill: %s (%d steps)", definition.name, len(steps))

    def list(self) -> list[str]:
        """Return a list of all loaded skill names."""
        return list(self._skills.keys())

    def get(self, name: str) -> SkillDefinition:
        """Get a skill definition by name.

        Raises:
            KeyError: If the skill is not found.
        """
        if name not in self._skills:
            available = ", ".join(self._skills.keys()) or "(none)"
            raise KeyError(f"Skill '{name}' not found. Available skills: {available}")
        return self._skills[name]

    def activate(self, name: str) -> SkillInstance:
        """Create a new SkillInstance and set it as the active skill.

        Args:
            name: The skill name to activate.

        Returns:
            A new SkillInstance with the first step in_progress.

        Raises:
            KeyError: If the skill is not found.
        """
        definition = self.get(name)
        instance = SkillInstance(definition)
        instance.activate()
        self._active = instance
        logger.info("Activated skill: %s", name)
        return instance

    @property
    def active(self) -> SkillInstance | None:
        """The currently active SkillInstance, or None."""
        return self._active

    def for_task_type(self, task_type: str) -> list[SkillDefinition]:
        """Return all skill definitions that match a given task type.

        Args:
            task_type: Task type string (e.g. 'migrate', 'analyze').

        Returns:
            List of matching SkillDefinition objects.
        """
        return [s for s in self._skills.values() if task_type in s.task_types]

    def catalog_text(self) -> str:
        """Return a markdown-formatted skill catalog for inclusion in the system prompt.

        Returns an empty string if no skills are loaded.
        """
        if not self._skills:
            return ""

        lines = [
            "## Available Skills",
            "",
            "| Skill | Description | Steps |",
            "|-------|-------------|-------|",
        ]
        for definition in self._skills.values():
            # Trim description to one line for the table
            short_desc = definition.description.strip().split("\n")[0].rstrip(".")
            lines.append(f"| {definition.name} | {short_desc} | {len(definition.steps)} |")

        lines += [
            "",
            "Use the `repl` tool to interact with skills:",
            "```",
            "  skills.list()                         # List all available skills",
            '  s = skills.activate("name")           # Activate a skill (starts first step)',
            "  s.current_step                        # See current step details",
            '  s.complete("step-id", findings)       # Complete a step with findings',
            "  s.next()                              # Move to next step",
            "  s.progress()                          # View progress summary",
            "  s.findings                            # All findings accumulated so far",
            "```",
        ]
        return "\n".join(lines)

    def __repr__(self) -> str:
        active_name = self._active.definition.name if self._active else None
        return f"<SkillRegistry skills={self.list()} active={active_name!r}>"
