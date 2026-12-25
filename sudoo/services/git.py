"""Git operations service."""

from pathlib import Path

from git import Repo
from git.exc import GitCommandError, InvalidGitRepositoryError

from sudoo.config import get_config
from sudoo.exceptions import GitError
from sudoo.utils.terminal import console, info
from sudoo.utils.version import parse_version

# Odoo repository URLs
ODOO_REPOS = {
    "odoo": "git@github.com:odoo/odoo.git",
    "enterprise": "git@github.com:odoo/enterprise.git",
    "design-themes": "git@github.com:odoo/design-themes.git",
}


def clone_or_pull(repo_url: str, dest_path: Path, branch: str | None = None) -> bool:
    """
    Clone a repository or pull if it already exists.

    Returns True if changes were made.
    """
    if dest_path.exists():
        try:
            repo = Repo(dest_path)
            if repo.is_dirty():
                console.print(f"[yellow]Warning: {dest_path} has uncommitted changes, skipping pull[/yellow]")
                return False

            # Fetch and pull
            origin = repo.remotes.origin
            origin.fetch()

            if branch:
                # Check if we're on the right branch
                if repo.active_branch.name != branch:
                    # Try to checkout branch
                    if branch in repo.heads:
                        repo.heads[branch].checkout()
                    else:
                        # Create local branch tracking remote
                        repo.create_head(branch, origin.refs[branch]).checkout()

            # Pull changes
            origin.pull()
            info(f"Updated {dest_path}")
            return True

        except InvalidGitRepositoryError as e:
            raise GitError(f"{dest_path} exists but is not a git repository") from e
        except GitCommandError as e:
            raise GitError(f"Git error in {dest_path}: {e}") from e
    else:
        # Clone repository
        info(f"Cloning {repo_url} to {dest_path}")
        try:
            clone_args: dict[str, str | int] = {"depth": 1}
            if branch:
                clone_args["branch"] = branch
            Repo.clone_from(repo_url, dest_path, **clone_args)
            return True
        except GitCommandError as e:
            raise GitError(f"Failed to clone {repo_url}: {e}") from e


def pull_odoo_repos(version: str, repos: list[str] | None = None) -> None:
    """
    Pull/clone Odoo repositories for a specific version.

    If repos is None, pulls all standard repos (odoo, enterprise, design-themes).
    """
    config = get_config()
    parsed = parse_version(version)
    branch = parsed.branch

    repos_to_pull = repos or list(ODOO_REPOS.keys())
    version_path = config.repos_path / branch

    for repo_name in repos_to_pull:
        if repo_name not in ODOO_REPOS:
            console.print(f"[yellow]Unknown repository: {repo_name}[/yellow]")
            continue

        repo_url = ODOO_REPOS[repo_name]
        repo_path = version_path / repo_name

        try:
            clone_or_pull(repo_url, repo_path, branch)
        except GitError as e:
            console.print(f"[red]Error with {repo_name}: {e}[/red]")


def clone_customer_repo(
    repo_url: str,
    dest_name: str | None = None,
    branch: str | None = None,
) -> Path:
    """
    Clone a customer repository.

    Returns the path to the cloned repository.
    """
    config = get_config()

    # Determine destination name
    if dest_name is None:
        # Extract from URL
        dest_name = repo_url.rstrip("/").split("/")[-1]
        if dest_name.endswith(".git"):
            dest_name = dest_name[:-4]

    dest_path = config.dev_path / dest_name

    if dest_path.exists():
        console.print(f"[yellow]Repository already exists at {dest_path}[/yellow]")
        # Just pull if it exists
        try:
            repo = Repo(dest_path)
            if branch and repo.active_branch.name != branch:
                if branch in repo.heads:
                    repo.heads[branch].checkout()
                else:
                    repo.remotes.origin.fetch(branch)
                    repo.create_head(branch, repo.remotes.origin.refs[branch]).checkout()
            repo.remotes.origin.pull()
        except (InvalidGitRepositoryError, GitCommandError) as e:
            raise GitError(f"Failed to update existing repo: {e}") from e
    else:
        clone_or_pull(repo_url, dest_path, branch)

    return dest_path
