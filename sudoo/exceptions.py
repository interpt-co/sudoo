"""Exception hierarchy and exit codes for sudoo."""

from enum import IntEnum


class ExitCode(IntEnum):
    """Exit codes for sudoo CLI."""

    SUCCESS = 0
    GENERAL_ERROR = 1
    CONFIG_ERROR = 2
    DATABASE_ERROR = 3
    ODOO_ERROR = 4
    SH_ERROR = 5  # Unstable feature
    VERSION_ERROR = 6
    GIT_ERROR = 7
    VENV_ERROR = 8
    LLM_ERROR = 9
    MIGRATION_ERROR = 10
    SCAFFOLD_ERROR = 11
    KNOWLEDGE_ERROR = 12
    WORKSPACE_ERROR = 13


class SudooError(Exception):
    """Base exception for sudoo errors."""

    exit_code: ExitCode = ExitCode.GENERAL_ERROR

    def __init__(self, message: str, exit_code: ExitCode | None = None):
        super().__init__(message)
        if exit_code is not None:
            self.exit_code = exit_code


class ConfigError(SudooError):
    """Configuration-related errors."""

    exit_code = ExitCode.CONFIG_ERROR


class DatabaseError(SudooError):
    """Database operation errors."""

    exit_code = ExitCode.DATABASE_ERROR


class InvalidDatabaseName(DatabaseError):
    """Invalid database name."""


class DatabaseNotFound(DatabaseError):
    """Database does not exist."""


class DatabaseExists(DatabaseError):
    """Database already exists."""


class OdooError(SudooError):
    """Odoo-related errors."""

    exit_code = ExitCode.ODOO_ERROR


class OdooBinNotFound(OdooError):
    """odoo-bin executable not found."""


class InvalidVersion(SudooError):
    """Invalid Odoo version."""

    exit_code = ExitCode.VERSION_ERROR


class UnsupportedVersion(InvalidVersion):
    """Odoo version is not supported (< 16.0)."""


class ShError(SudooError):
    """Odoo.sh-related errors (unstable feature)."""

    exit_code = ExitCode.SH_ERROR


class ShSessionError(ShError):
    """Session-related SH errors (expired cookie, auth failure)."""


class ShConnectionError(ShError):
    """Connection to Odoo.sh failed."""


class GitError(SudooError):
    """Git operation errors."""

    exit_code = ExitCode.GIT_ERROR


class VenvError(SudooError):
    """Virtual environment errors."""

    exit_code = ExitCode.VENV_ERROR


class PyenvNotFound(VenvError):
    """Pyenv is not installed or not in PATH."""


class LLMError(SudooError):
    """LLM/Claude API errors."""

    exit_code = ExitCode.LLM_ERROR


class MigrationError(SudooError):
    """Migration generation errors."""

    exit_code = ExitCode.MIGRATION_ERROR


class ScaffoldError(SudooError):
    """Module scaffolding errors."""

    exit_code = ExitCode.SCAFFOLD_ERROR


class SnapshotError(SudooError):
    """The data of an Odoo version cannot be downloaded or built."""


class KnowledgeError(SudooError):
    """Knowledge base errors."""

    exit_code = ExitCode.KNOWLEDGE_ERROR


class WorkspaceError(SudooError):
    """Workspace/Docker errors."""

    exit_code = ExitCode.WORKSPACE_ERROR


class DockerNotFound(WorkspaceError):
    """Docker or docker compose not found."""
