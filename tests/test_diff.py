"""Test the diff command."""

# mypy: ignore-errors
# flake8: noqa

from tests.workspace import (
    dfetch,
    git_commit,
    git_superproject,
    project,
    requires_svn,
    sh,
    svn_commit,
    svn_repo,
    write_files,
    write_manifest,
)


def _vendored(tmp_path, monkeypatch, files):
    remote = git_commit(tmp_path / "remote", files)
    main = git_superproject(tmp_path / "super", project("lib", remote))
    monkeypatch.chdir(main)
    return remote, main


def test_diff_with_non_utf8_content(tmp_path, monkeypatch):
    """The patch has exactly the same bytes as the files."""
    remote, main = _vendored(tmp_path, monkeypatch, {"a": b"\xe9t\xe9\nb\n"})
    write_files(main, {"lib/a": b"\xe9t\xe9\nc\n"})

    assert dfetch("diff", "lib")

    sh("git", "apply", main / "lib.patch", cwd=remote)
    assert (remote / "a").read_bytes() == b"\xe9t\xe9\nc\n"
