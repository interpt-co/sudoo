"""Tests for WorkspaceManager with mocked subprocess."""

from unittest.mock import MagicMock, patch

import pytest

from sudoo.exceptions import DockerNotFound, WorkspaceError
from sudoo.workspace.manager import WorkspaceManager, _check_docker


class TestCheckDocker:
    def test_finds_docker_compose_v2(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            assert _check_docker() == "docker compose"

    def test_falls_back_to_v1(self):
        def side_effect(*args, **kwargs):
            raise FileNotFoundError

        with (
            patch("subprocess.run", side_effect=side_effect),
            patch("shutil.which", return_value="/usr/bin/docker-compose"),
        ):
            assert _check_docker() == "docker-compose"

    def test_raises_when_not_found(self):
        def side_effect(*args, **kwargs):
            raise FileNotFoundError

        with (
            patch("subprocess.run", side_effect=side_effect),
            patch("shutil.which", return_value=None),
            pytest.raises(DockerNotFound),
        ):
            _check_docker()


class TestWorkspaceManager:
    def test_up_missing_workspace(self, tmp_path):
        manager = WorkspaceManager(tmp_path / "nope")
        with pytest.raises(WorkspaceError, match="No workspace found"):
            manager.up()

    def test_down_missing_workspace(self, tmp_path):
        manager = WorkspaceManager(tmp_path / "nope")
        with pytest.raises(WorkspaceError, match="No workspace found"):
            manager.down()

    def test_status_missing_workspace(self, tmp_path):
        manager = WorkspaceManager(tmp_path / "nope")
        with pytest.raises(WorkspaceError, match="No workspace found"):
            manager.status()

    def test_up_calls_compose(self, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("sudoo.workspace.manager._run_compose") as mock_compose:
            manager.up()
            mock_compose.assert_called_once_with(tmp_path, "up", "-d")

    def test_down_calls_compose(self, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("sudoo.workspace.manager._run_compose") as mock_compose:
            manager.down()
            mock_compose.assert_called_once_with(tmp_path, "down")

    def test_status_returns_output(self, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("sudoo.workspace.manager._run_compose") as mock_compose:
            mock_compose.return_value = MagicMock(stdout="container1 running\n")
            result = manager.status()
            assert "running" in result

    def test_logs_follow(self, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("sudoo.workspace.manager._run_compose") as mock_compose:
            manager.logs(follow=True, tail=50)
            mock_compose.assert_called_once_with(tmp_path, "logs", "--tail", "50", "-f")

    def test_logs_no_follow(self, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("sudoo.workspace.manager._run_compose") as mock_compose:
            manager.logs(follow=False)
            mock_compose.assert_called_once_with(tmp_path, "logs", "--tail", "100")

    @patch("sudoo.workspace.manager._check_docker", return_value="docker compose")
    def test_send_prompt(self, mock_docker, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            manager.send_prompt("focus on the UI")
            mock_run.assert_called_once()
            call_args = mock_run.call_args[0][0]
            assert "tmux" in call_args
            assert "focus on the UI" in call_args

    @patch("sudoo.workspace.manager._check_docker", return_value="docker compose")
    def test_send_prompt_failure(self, mock_docker, tmp_path):
        (tmp_path / "docker-compose.yml").write_text("version: '3'")
        manager = WorkspaceManager(tmp_path)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stderr=b"no session")
            with pytest.raises(WorkspaceError, match="Failed to send prompt"):
                manager.send_prompt("test")

    def test_create_validates_context(self, tmp_path):
        from unittest.mock import patch as _patch

        from sudoo.workspace.context import WorkspaceContext

        with _patch("sudoo.workspace.context.get_config") as mock_cfg:
            from sudoo.config import SudooConfig

            mock_cfg.return_value = SudooConfig(odoo_source_path=tmp_path)

            ctx = WorkspaceContext(
                task_type="invalid",
                task_description="test",
                odoo_version="19.0",
                odoo_source_path=tmp_path / "nope",
                workspace_dir=tmp_path / ".ws",
                anthropic_api_key="key",
            )
            manager = WorkspaceManager()
            with pytest.raises(WorkspaceError, match="validation failed"):
                manager.create(ctx)

    @patch("sudoo.workspace.manager._run_compose")
    @patch("webbrowser.open")
    def test_summon_full_flow(self, mock_browser, mock_compose, tmp_path):
        from unittest.mock import patch as _patch

        from sudoo.workspace.context import WorkspaceContext

        with _patch("sudoo.workspace.context.get_config") as mock_cfg:
            from sudoo.config import SudooConfig

            mock_cfg.return_value = SudooConfig(odoo_source_path=tmp_path)

            ctx = WorkspaceContext(
                task_type="scaffold",
                task_description="delivery zones",
                odoo_version="19.0",
                workspace_dir=tmp_path / ".ws",
                anthropic_api_key="test-key",
            )

            # Mock render_workspace to create the compose file (like the real one does)
            def fake_render(c):
                c.workspace_dir.mkdir(parents=True, exist_ok=True)
                (c.workspace_dir / "docker-compose.yml").write_text("services: {}")
                return c.workspace_dir

            with _patch("sudoo.workspace.manager.render_workspace", side_effect=fake_render) as mock_render:
                manager = WorkspaceManager(ctx.workspace_dir)
                urls = manager.summon(ctx)

                mock_render.assert_called_once_with(ctx)
                assert mock_compose.call_count == 2  # build + up
                mock_browser.assert_called_once()
                assert "Web UI" in urls
                assert "Odoo" in urls
