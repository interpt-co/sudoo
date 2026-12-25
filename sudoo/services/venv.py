"""Virtual environment management service."""

import os
import shutil
import subprocess
from pathlib import Path

from sudoo.config import get_config
from sudoo.exceptions import PyenvNotFound, VenvError
from sudoo.utils.paths import get_version_path
from sudoo.utils.terminal import info, last_lines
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


def _first_that_works(commands: list[list[str]]) -> str:
    """Run one command after the other until one works. Returns nothing then, and otherwise why the last one failed."""
    reason = f"There is no {' or '.join(command[0] for command in commands)} on this computer."
    for command in commands:
        if shutil.which(command[0]):
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode == 0:
                return ""
            reason = f"{Path(command[0]).name} says: {last_lines(result.stderr or result.stdout)}"
    return reason


def create_venv(version: str) -> None:
    """Create the virtual environment for an Odoo version, with the Python that this version needs."""
    parsed = parse_version(version)
    python = parsed.python_version
    path = get_venv_path(version)
    info(f"Creating virtual environment: Python {python} (odoo_{parsed.branch})")

    if get_config().use_pyenv:
        reason = _first_that_works([["pyenv", "virtualenv", "--force", python, f"odoo_{parsed.branch}"]])
        remedy = f"Run 'pyenv install {python}' first."
    else:
        shutil.rmtree(path, ignore_errors=True)  # what is left of one whose Python is gone
        path.parent.mkdir(parents=True, exist_ok=True)
        uv = ["uv", "venv", "--seed", "--python", python, str(path)]  # also downloads the Python
        reason = _first_that_works([uv, [f"python{python}", "-m", "venv", "--clear", str(path)]])
        remedy = "Install uv, which brings the right one: https://docs.astral.sh/uv/getting-started/installation/"
        if reason:
            shutil.rmtree(path, ignore_errors=True)  # half an environment would count as a finished one next time
    if reason:
        raise VenvError(f"Odoo {version} needs Python {python}, which could not be set up. {remedy} {reason}")


def _system_packages(version: str) -> str:
    """What this computer needs besides Python: PyPI has psycopg2 and python-ldap only as source."""
    if not shutil.which("apt-get"):
        return "a C compiler and the development files of PostgreSQL (with pg_config), OpenLDAP and SASL"
    packages = "build-essential libpq-dev libldap2-dev libsasl2-dev"
    # A Python from uv or pyenv has its own header files. The one of Debian and Ubuntu has them in a package.
    code = "import os, sysconfig; print(os.path.isfile(sysconfig.get_path('include') + '/Python.h'))"
    if b"False" in subprocess.run([str(get_python_bin(version)), "-c", code], capture_output=True).stdout:
        packages += f" python{_python_number(version)}-dev"
    return f"what this command installs: 'sudo apt-get install {packages}'"


def install_requirements(version: str) -> None:
    """Install the packages that Odoo needs in its virtual environment."""
    odoo = get_version_path(version) / "odoo"
    python = str(get_python_bin(version))
    info("Installing the Python packages that Odoo needs. This takes a few minutes, once per Odoo version.")
    # setuptools 82 no longer has pkg_resources, which Odoo 16.0 and 17.0 use. The rest is for tests and debugging.
    extra = ["wheel", "setuptools<82", "pudb", "ipdb", "websocket-client", "phonenumbers"]
    packages = [*extra, "-r", str(odoo / "requirements.txt")]
    reason = _first_that_works(
        [["uv", "pip", "install", "--python", python, *packages], [python, "-m", "pip", "install", *packages]]
    )
    if reason:
        raise VenvError(
            f"The Python packages of Odoo {version} could not be installed. Some are built on this computer. If that "
            f"failed, install {_system_packages(version)}. Then run the command again. {reason}"
        )


def _has_odoo_packages(version: str) -> bool:
    """Whether the main packages of Odoo are there. pip installs all of them or none."""
    command = [str(get_python_bin(version)), "-c", "import babel, lxml, psycopg2, werkzeug"]
    return subprocess.run(command, capture_output=True).returncode == 0


def _python_number(version: str) -> str:
    code = "import sysconfig; print(sysconfig.get_python_version())"
    return subprocess.run([str(get_python_bin(version)), "-c", code], capture_output=True, text=True).stdout.strip()


def ensure_venv(version: str) -> None:
    """Make sure that the virtual environment of an Odoo version is there, with everything Odoo needs."""
    if venv_exists(version) and _has_odoo_packages(version):
        return
    # An empty one that sudoo made with another Python before cannot be completed: not every Python has the packages.
    if not venv_exists(version) or _python_number(version) != parse_version(version).python_version:
        create_venv(version)
    install_requirements(version)
