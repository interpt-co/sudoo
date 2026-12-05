"""Tests for shell_service preamble generation."""

from __future__ import annotations

import ast

from sudoo.workspace.files import shell_service


class TestGeneratePreamble:
    """Test the preamble code generator."""

    def test_preamble_is_valid_python(self):
        """Generated preamble must be syntactically valid Python."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        # Should not raise SyntaxError
        ast.parse(code)

    def test_preamble_contains_helper_functions(self):
        """All 8 helper functions must be defined in the preamble."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        expected_helpers = [
            "def model_info(",
            "def count(",
            "def sample(",
            "def sql(",
            "def installed_modules(",
            "def field_info(",
            "def method_source(",
            "def list_methods(",
        ]
        for helper in expected_helpers:
            assert helper in code, f"Missing helper: {helper}"

    def test_preamble_disables_commit(self):
        """Preamble must monkey-patch cr.commit."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        assert "cr.commit" in code or "env.cr.commit" in code

    def test_preamble_loads_snapshots(self):
        """Preamble must reference SnapshotStore for loading."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        assert "SnapshotStore" in code
        assert "/opt/snapshots" in code

    def test_preamble_loads_knowledge_base(self):
        """Preamble must load KB pairs for adjacent versions."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        assert "KnowledgeLoader" in code

    def test_preamble_starts_ipython_kernel(self):
        """Preamble must call embed_kernel with correct connection file."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        assert "embed_kernel" in code
        assert "/tmp/sudoo-shell-kernel.json" in code

    def test_preamble_adds_venv_to_sys_path(self):
        """Preamble must add sudoo venv site-packages to sys.path."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/sudoo-shell-kernel.json",
        )
        assert "/opt/sudoo-venv" in code
        assert "sys.path" in code

    def test_preamble_connection_file_kwarg(self):
        """Connection file must be passed as kwarg to embed_kernel."""
        code = shell_service.generate_preamble(
            snapshot_dir="/opt/snapshots",
            connection_file="/tmp/test-kernel.json",
        )
        assert "connection_file" in code
        assert "/tmp/test-kernel.json" in code
