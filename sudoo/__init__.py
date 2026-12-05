"""sudoo - Odoo intelligence MCP server and CLI."""

import os

# Prevent GitPython from raising ImportError in minimal containers without a git binary.
os.environ.setdefault("GIT_PYTHON_REFRESH", "quiet")

__version__ = "1.0.0"
