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


def test_diff_with_non_ascii_file_name(tmp_path, monkeypatch):
    """Files that git would quote end up in the patch."""
    _, main = _vendored(tmp_path, monkeypatch, {"a": "1\n"})
    write_files(main, {"lib/é.txt": "hi\n"})

    assert dfetch("diff", "lib")
    assert "+++ b/é.txt" in (main / "lib.patch").read_text(encoding="utf-8")


def test_diff_of_project_with_slash_in_name(tmp_path, monkeypatch):
    """The directory of the patch is created if needed."""
    remote = git_commit(tmp_path / "remote", {"a": "1\n"})
    # With this destination there is no directory "org" yet
    entry = project("org/lib", remote, dst="ext")
    main = git_superproject(tmp_path / "super", entry)
    monkeypatch.chdir(main)
    write_files(main, {"ext/a": "2\n"})

    assert dfetch("diff", "org/lib")
    assert (main / "org" / "lib.patch").is_file()


@requires_svn
def test_diff_with_untracked_directory_in_svn(tmp_path, monkeypatch):
    """Svn only lists the directory, the files in it are part of the patch."""
    url = svn_repo(tmp_path / "remote", {"a": "1\n"})
    sh("svnadmin", "create", tmp_path / "central")
    main = tmp_path / "super"
    sh("svn", "checkout", (tmp_path / "central").as_uri(), main)
    write_manifest(main, project("lib", url))
    monkeypatch.chdir(main)
    assert dfetch("update")
    svn_commit(main)
    write_files(main, {"lib/new/file": "added\n"})

    assert dfetch("diff", "lib")
    assert "+added" in (main / "lib.patch").read_text()


def test_diff_does_not_write_outside_of_superproject(tmp_path, monkeypatch):
    """The name of a project decides where the patch is written."""
    remote = git_commit(tmp_path / "remote", {"a": "1\n"})
    entry = project("../outside/lib", remote, dst="lib")
    main = git_superproject(tmp_path / "super", entry)
    monkeypatch.chdir(main)
    write_files(main, {"lib/a": "2\n"})

    assert not dfetch("diff", "../outside/lib")
    assert not (tmp_path / "outside").exists()


def test_new_file_that_is_not_utf8_survives_update(tmp_path, monkeypatch):
    """What *Dfetch* writes to a patch, it can apply as well."""
    remote, main = _vendored(tmp_path, monkeypatch, {"a": "1\n"})
    content = b"\xe9t\xe9\r\n\xe9\n"
    write_files(main, {"lib/sub/new": content, "lib/plain": "text\n"})
    assert dfetch("diff", "lib")
    write_manifest(main, project("lib", remote, patch="lib.patch"))

    assert dfetch("update", "--force")
    assert (main / "lib" / "sub" / "new").read_bytes() == content
    assert (main / "lib" / "plain").read_text() == "text\n"
