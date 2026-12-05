"""Odoo.sh API connector service.

WARNING: This module uses undocumented Odoo.sh APIs and may break without notice.
"""

import re
import subprocess
from dataclasses import dataclass
from typing import Any

import requests
from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from sudoo.exceptions import ShConnectionError, ShError, ShSessionError
from sudoo.utils.terminal import console, unstable_warning


@dataclass
class ShCredentials:
    """Credentials for Odoo.sh access."""

    login: str
    password: str
    github_user: str = ""


class ShConnector:
    """
    Odoo.sh API connector.

    WARNING: Uses undocumented APIs that may change or break without notice.
    """

    HEADERS = {"user-agent": "sudoo (Compound Odoo development tool)"}

    def __init__(self, credentials: ShCredentials, repo_name: str = ""):
        self.credentials = credentials
        self.repo = repo_name
        self.session: requests.Session | None = None
        self.impersonation_csrf_token: str | None = None
        self.repos: list[dict[str, Any]] = []

    def _extract_csrf_token(self, response: requests.Response) -> str | None:
        """Extract CSRF token from a response."""
        soup = BeautifulSoup(response.content, "html.parser")
        found = soup.find("input", attrs={"name": "csrf_token"})

        if isinstance(found, NavigableString):
            return str(found.getText())

        if isinstance(found, Tag):
            value = found.get("value")
            if isinstance(value, list):
                return " ".join(value)
            return str(value) if value else None

        return None

    def connect(self) -> bool:
        """
        Connect to Odoo.sh and authenticate.

        Returns True on success, False on failure (with warning printed).
        """
        unstable_warning("Odoo.sh connector")

        impersonate_page_url = "/_odoo/support"

        try:
            self.session = requests.Session()

            # Get login page
            resp = self.session.get(
                f"https://www.odoo.sh/web/login?debug=1&redirect={impersonate_page_url}",
                headers=self.HEADERS,
            )

            csrf_token = self._extract_csrf_token(resp) or ""

            # Login
            login_data = {
                "redirect": impersonate_page_url,
                "login": self.credentials.login,
                "password": self.credentials.password,
                "csrf_token": csrf_token,
            }

            login_page_url = "https://www.odoo.sh/web/login"
            resp = self.session.post(login_page_url, data=login_data, headers=self.HEADERS)

            if resp.status_code != 200 or resp.url == login_page_url:
                console.print("[yellow]Failed to log in to Odoo.sh. Check your credentials.[/yellow]")
                return False

            if impersonate_page_url not in resp.url:
                console.print(f"[yellow]Unexpected redirect: {resp.url}[/yellow]")
                return False

            self.impersonation_csrf_token = self._extract_csrf_token(resp)

            # Get available repos
            self.repos = self._jsonrpc("https://www.odoo.sh/support/json/repos")

            return True

        except requests.RequestException as e:
            console.print(f"[yellow]Failed to connect to Odoo.sh: {e}[/yellow]")
            return False

    def _jsonrpc(self, url: str, params: dict | None = None, retry: int = 3) -> Any:
        """Make a JSON-RPC call to Odoo.sh."""
        if self.session is None:
            raise ShSessionError("Not connected to Odoo.sh")

        data = {
            "jsonrpc": "2.0",
            "method": "call",
            "params": params or {},
        }

        try:
            resp = self.session.post(url, json=data, headers=self.HEADERS)
            resp_data = resp.json()
        except Exception as e:
            if retry > 0:
                return self._jsonrpc(url, params, retry - 1)
            raise ShConnectionError(f"JSON-RPC call failed: {e}") from e

        if "result" not in resp_data:
            error = resp_data.get("error", {})
            error_message = error.get("message", str(resp_data))
            if "Session Expired" in error_message:
                raise ShSessionError("Odoo.sh session expired")
            raise ShError(f"Odoo.sh error: {error_message}")

        return resp_data["result"]

    def _call_kw(self, model: str, method: str, args: list, kwargs: dict | None = None) -> Any:
        """Call a model method via JSON-RPC."""
        url = f"https://www.odoo.sh/web/dataset/call_kw/{model}/{method}"
        params = {
            "model": model,
            "method": method,
            "args": args,
            "kwargs": kwargs or {},
        }
        return self._jsonrpc(url, params)

    def _get_matching_repos(self) -> list[dict]:
        """Find repos matching the configured repo name."""
        return [
            repo
            for repo in self.repos
            if repo.get("project_name") == self.repo
            or repo.get("full_name") == self.repo
            or (repo.get("full_name") and re.search(rf"(?<=/){self.repo}$", repo.get("full_name", "")))
        ]

    def impersonate(self) -> bool:
        """Impersonate a user to access the repository."""
        if not self.session:
            return False

        matching_repos = self._get_matching_repos()
        if not matching_repos:
            console.print(f"[yellow]Repository '{self.repo}' not found[/yellow]")
            return False

        matching_repos_users = []
        for repo in matching_repos:
            users = self._jsonrpc(
                "https://www.odoo.sh/support/json/repo_users",
                {"repository_id": repo["id"]},
            )
            matching_users = [user for user in users if user.get("username") == self.credentials.github_user] or list(
                users[:1]
            )
            if len(matching_users) == 1:
                matching_repos_users.append((repo, matching_users[0]))

        if len(matching_repos_users) != 1:
            console.print("[yellow]Could not determine user for impersonation[/yellow]")
            return False

        repo, user = matching_repos_users[0]

        impersonation_data = {
            "csrf_token": self.impersonation_csrf_token,
            "repository_id": repo["id"],
            "hosting_user_id": user["hosting_user_id"][0],
            "repository_search": f"{repo['full_name']}+({repo['project_name']})",
        }

        try:
            resp = self.session.post(
                "https://www.odoo.sh/support/impersonate",
                data=impersonation_data,
                headers=self.HEADERS,
            )
            if resp.status_code != 200:
                console.print("[yellow]Failed to impersonate[/yellow]")
                return False
        except requests.RequestException:
            return False

        return True

    def get_branch_info(self, branch: str) -> dict | None:
        """Get information about a branch."""
        results = self._call_kw(
            "paas.branch",
            "search_read",
            [
                [["repository_id.name", "=", self.repo], ["name", "=", branch]],
                [],
            ],
        )
        return results[0] if results else None

    def get_build_ssh(self, branch: str) -> str | None:
        """Get SSH URL for the latest build on a branch."""
        branch_info = self.get_branch_info(branch)
        if not branch_info:
            return None

        last_build = branch_info.get("last_build_id")
        if not last_build:
            return None

        build_id, build_name = last_build
        return f"{build_id}@{build_name}.dev.odoo.com"

    def rebuild_branch(self, branch: str) -> bool:
        """Trigger a rebuild of a branch."""
        project_info = self._call_kw(
            "paas.repository",
            "search_read",
            [
                [["name", "=", self.repo]],
                ["project_url"],
            ],
        )
        if not project_info:
            return False

        project_url = project_info[0].get("project_url")
        if not project_url:
            return False

        self._jsonrpc(f"{project_url}/branch/rebuild", {"branch": branch})
        return True

    @staticmethod
    def ssh_command(
        ssh_url: str,
        command: str,
        check: bool = True,
        capture_output: bool = False,
    ) -> subprocess.CompletedProcess:
        """Run a command via SSH on an Odoo.sh build."""
        return subprocess.run(
            ["ssh", ssh_url, "-o", "StrictHostKeyChecking=no", command],
            check=check,
            capture_output=capture_output,
            text=True,
        )

    def download_dump(
        self,
        branch: str,
        output_path: str,
        filestore: bool = True,
    ) -> bool:
        """Download a database dump from Odoo.sh."""
        ssh_url = self.get_build_ssh(branch)
        if not ssh_url:
            console.print(f"[yellow]Could not get SSH URL for branch '{branch}'[/yellow]")
            return False

        # Create dump on server
        dump_type = "dump.sql" if not filestore else "dump.zip"
        script = f"""
        cd /home/odoo
        pg_dump -O -U odoo odoo > {dump_type}
        """

        if filestore:
            script += """
            zip -r dump.zip dump.sql .local/share/Odoo/filestore/odoo
            rm dump.sql
            """

        try:
            self.ssh_command(ssh_url, f"bash -c '{script}'")

            # Download
            subprocess.run(
                ["scp", "-o", "StrictHostKeyChecking=no", f"{ssh_url}:/home/odoo/{dump_type}", output_path],
                check=True,
            )

            # Cleanup
            self.ssh_command(ssh_url, f"rm /home/odoo/{dump_type}", check=False)

            return True
        except subprocess.CalledProcessError:
            return False
