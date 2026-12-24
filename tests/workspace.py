"""Helpers for tests that run *Dfetch* against real repositories on disk."""

import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from dfetch.__main__ import DfetchFatalException, run

requires_svn = pytest.mark.skipif(
    not (shutil.which("svn") and shutil.which("svnadmin")), reason="svn not installed"
)


def _settings_environment(*settings: str) -> dict[str, str]:
    """Create the environment variables that make git use *settings* (``key=value``)."""
    env = {"GIT_CONFIG_COUNT": str(len(settings))}
    for idx, setting in enumerate(settings):
        key, _, value = setting.partition("=")
        env |= {f"GIT_CONFIG_KEY_{idx}": key, f"GIT_CONFIG_VALUE_{idx}": value}
    return env


# Don't depend on the identity and the settings of whoever runs the tests
_GIT_SETTINGS = ["commit.gpgsign=false", "tag.gpgsign=false", "core.excludesFile="]
_ENVIRONMENT = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    **_settings_environment(*_GIT_SETTINGS),
}


def sh(*cmd: object, cwd: object = ".") -> str:
    """Run *cmd*, raise if it fails and return its output."""
    return subprocess.run(
        [str(part) for part in cmd],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        env={**os.environ, **_ENVIRONMENT},
    ).stdout.decode()


def git_setting(monkeypatch: pytest.MonkeyPatch, setting: str) -> None:
    """Let *Dfetch* run git with *setting* (``key=value``), like a user could have."""
    for name, value in _settings_environment(setting).items():
        monkeypatch.setenv(name, value)


def write_files(root: Path, files: Mapping[str, str | bytes]) -> None:
    """Write all *files* (relative path to content) below *root*."""
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())


def git_commit(path: Path, files: Mapping[str, str | bytes] | None = None) -> Path:
    """Commit *files* and any other change in *path*, create the repo if needed."""
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        sh("git", "init", "-b", "main", cwd=path)
    write_files(path, files or {})
    sh("git", "add", "-A", cwd=path)
    sh("git", "commit", "-q", "-m", "Commit", cwd=path)
    return path


def svn_repo(path: Path, files: Mapping[str, str | bytes]) -> str:
    """Create an svn repo with *files* on trunk and return its url."""
    sh("svnadmin", "create", path)
    url = path.as_uri()
    sh("svn", "mkdir", "-m", "Layout", *(f"{url}/{d}" for d in _SVN_LAYOUT))
    svn_commit(path.with_name(f"{path.name}-wc"), files, f"{url}/trunk")
    return url


_SVN_LAYOUT = ("trunk", "tags", "branches")


def svn_commit(
    path: Path, files: Mapping[str, str | bytes] | None = None, url: str = ""
) -> Path:
    """Commit *files* and any new file in working copy *path*, optionally from *url*."""
    if url:
        sh("svn", "checkout", url, path)
    write_files(path, files or {})
    sh("svn", "add", "--force", ".", cwd=path)
    sh("svn", "commit", "-m", "Commit", cwd=path)
    sh("svn", "update", cwd=path)
    return path


def project(name: str, url: object, **attributes: str) -> str:
    """Create the manifest entry of a single project."""
    lines = [f"  - name: {name}", f"    url: {url}"]
    return "\n".join(lines + [f"    {key}: {val}" for key, val in attributes.items()])


def write_manifest(directory: Path, *projects: str) -> None:
    """Write a manifest with *projects* to *directory*."""
    directory.mkdir(parents=True, exist_ok=True)
    header = "manifest:\n  version: '0.0'\n  projects:\n"
    (directory / "dfetch.yaml").write_text(header + "\n".join(projects) + "\n")


def dfetch(*args: str) -> bool:
    """Run *Dfetch* like from the command line, return True if it succeeded."""
    try:
        run(list(args))
    except DfetchFatalException:
        return False
    return True


def git_superproject(path: Path, *projects: str) -> Path:
    """Create a git superproject at *path* in which *projects* are vendored."""
    write_manifest(path, *projects)
    git_commit(path)
    previous = Path.cwd()
    os.chdir(path)
    try:
        assert dfetch("update")
    finally:
        os.chdir(previous)
    return git_commit(path)


def list_files(path: Path) -> list[str]:
    """List all files below *path*, except for the metadata of *Dfetch*."""
    return sorted(
        file.relative_to(path).as_posix()
        for file in path.rglob("*")
        if file.is_file() and ".dfetch_data" not in file.name
    )
