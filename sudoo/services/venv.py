"""Virtual environment management service."""

import os
import subprocess
from pathlib import Path

from sudoo.config import get_config
from sudoo.exceptions import PyenvNotFound, VenvError
from sudoo.utils.terminal import console, info
from sudoo.utils.version import parse_version


def get_pyenv_root() -> Path:
    """Get the pyenv root directory."""
    pyenv_root = os.environ.get("PYENV_ROOT")
    if pyenv_root:
        return Path(pyenv_root)

    # Try to get from pyenv command
    result = subprocess.run(["pyenv", "root"], capture_output=True, text=True)
    if result.returncode != 0:
        raise PyenvNotFound("pyenv is not installed or not in PATH")

    return Path(result.stdout.strip())


def get_venv_path(version: str, use_pyenv: bool | None = None) -> Path:
    """
    Get the path to the virtual environment for an Odoo version.

    Standard virtualenv: <repos_path>/<version>/venv.odoo_<version>
    Pyenv virtualenv: ~/.pyenv/versions/odoo_<version>
    """
    config = get_config()
    if use_pyenv is None:
        use_pyenv = config.use_pyenv

    parsed = parse_version(version)
    branch = parsed.branch

    if use_pyenv:
        pyenv_root = get_pyenv_root()
        return pyenv_root / "versions" / f"odoo_{branch}"
    else:
        return config.repos_path / branch / f"venv.odoo_{branch}"


def get_python_bin(version: str, use_pyenv: bool | None = None) -> Path:
    """Get the path to the Python binary in the virtual environment."""
    venv_path = get_venv_path(version, use_pyenv)
    return venv_path / "bin" / "python"


def venv_exists(version: str, use_pyenv: bool | None = None) -> bool:
    """Check if a virtual environment exists for an Odoo version."""
    python_bin = get_python_bin(version, use_pyenv)
    return python_bin.is_file()


def create_venv(version: str, use_pyenv: bool | None = None, force: bool = False) -> Path:
    """
    Create a virtual environment for an Odoo version.

    Returns the path to the created virtual environment.
    """
    config = get_config()
    if use_pyenv is None:
        use_pyenv = config.use_pyenv

    parsed = parse_version(version)
    python_version = parsed.python_version
    branch = parsed.branch

    venv_path = get_venv_path(version, use_pyenv)

    if venv_path.exists() and not force:
        return venv_path

    info(f"Creating virtual environment: Python {python_version} (odoo_{branch})")

    if use_pyenv:
        # Create using pyenv virtualenv
        result = subprocess.run(
            ["pyenv", "virtualenv", python_version, f"odoo_{branch}"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            if "already exists" in result.stderr:
                return venv_path
            raise VenvError(f"Failed to create pyenv virtualenv: {result.stderr}")
    else:
        # Create using standard virtualenv
        venv_parent = venv_path.parent
        venv_parent.mkdir(parents=True, exist_ok=True)

        result = subprocess.run(
            ["virtualenv", f"--python={python_version}", str(venv_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            if "not found" in result.stderr:
                raise VenvError("virtualenv not found. Install it with: sudo apt install python3-virtualenv")
            if "not in PATH" in result.stderr or "No such file" in result.stderr:
                raise VenvError(
                    f"Python {python_version} not found. Install it with:\n"
                    f"  sudo add-apt-repository ppa:deadsnakes/ppa\n"
                    f"  sudo apt update\n"
                    f"  sudo apt install -y python{python_version} python{python_version}-dev python{python_version}-distutils"
                )
            raise VenvError(f"Failed to create virtualenv: {result.stderr}")

    return venv_path


def install_requirements(version: str, requirements_paths: list[Path] | None = None) -> None:
    """Install requirements in the virtual environment."""
    python_bin = get_python_bin(version)
    if not python_bin.is_file():
        raise VenvError(f"Virtual environment not found for {version}")

    # Always install base packages
    base_packages = ["pip", "wheel", "setuptools", "pudb", "ipdb", "websocket-client", "phonenumbers"]
    result = subprocess.run(
        [str(python_bin), "-m", "pip", "install", "--upgrade", *base_packages],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        console.print(f"[yellow]Warning: Failed to install base packages: {result.stderr}[/yellow]")

    # Install from requirements files
    if requirements_paths:
        for req_path in requirements_paths:
            if req_path.is_file():
                result = subprocess.run(
                    [str(python_bin), "-m", "pip", "install", "-r", str(req_path)],
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    console.print(f"[yellow]Warning: Failed to install {req_path}: {result.stderr}[/yellow]")


def ensure_venv(version: str, use_pyenv: bool | None = None) -> Path:
    """Ensure a virtual environment exists, creating it if necessary."""
    if not venv_exists(version, use_pyenv):
        return create_venv(version, use_pyenv)
    return get_venv_path(version, use_pyenv)
