"""Test the freeze command."""

# mypy: ignore-errors
# flake8: noqa

from tests.workspace import (
    dfetch,
    git_commit,
    git_superproject,
    project,
    sh,
    write_manifest,
)


def test_freeze_replaces_a_tag_that_was_not_fetched_yet(tmp_path, monkeypatch):
    """The manifest describes what is on disk after freezing."""
    remote = git_commit(tmp_path / "remote", {"a": "1"})
    sh("git", "tag", "v1", cwd=remote)
    sha = sh("git", "rev-parse", "HEAD", cwd=git_commit(remote, {"a": "2"})).strip()
    main = git_superproject(tmp_path / "super", project("lib", remote))
    write_manifest(main, project("lib", remote, tag="v1"))
    monkeypatch.chdir(main)

    assert dfetch("freeze")

    manifest = (main / "dfetch.yaml").read_text()
    assert sha in manifest
    assert "tag:" not in manifest
