"""Test the diff command."""

# mypy: ignore-errors
# flake8: noqa

import os

import pytest

from dfetch.vcs.svn import SvnRepo
from tests.workspace import (
    dfetch,
    git_commit,
    git_setting,
    git_superproject,
    list_files,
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


def _vendored_in_svn(tmp_path, monkeypatch):
    url = svn_repo(tmp_path / "remote", {"a": "1\n"})
    sh("svnadmin", "create", tmp_path / "central")
    main = tmp_path / "super"
    sh("svn", "checkout", (tmp_path / "central").as_uri(), main)
    write_manifest(main, project("lib", url))
    monkeypatch.chdir(main)
    assert dfetch("update")
    return svn_commit(main)


@requires_svn
def test_diff_with_untracked_directory_in_svn(tmp_path, monkeypatch):
    """Svn only lists the directory, the files in it are part of the patch."""
    main = _vendored_in_svn(tmp_path, monkeypatch)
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


@requires_svn
def test_diff_leaves_out_ignored_files_in_untracked_directory(tmp_path, monkeypatch):
    """Svn would not add these files either."""
    main = _vendored_in_svn(tmp_path, monkeypatch)
    sh("svn", "propset", "svn:global-ignores", "*.gen", ".")
    names = ["keep.c", "default.o", "inherited.gen", "dir.gen/file"]
    write_files(main, {f"lib/new/{name}": f"{name}\n" for name in names})

    assert dfetch("diff", "lib")

    patch = (main / "lib.patch").read_text()
    assert [name for name in names if f"+{name}" in patch] == ["keep.c"]


@requires_svn
@pytest.mark.skipif(os.name == "nt", reason="Symlinks need extra rights on Windows")
def test_diff_does_not_follow_untracked_link_in_svn(tmp_path, monkeypatch):
    """Files outside of the project don't belong in a patch you share."""
    main = _vendored_in_svn(tmp_path, monkeypatch)
    write_files(tmp_path / "private", {"file": "secret\n"})
    (main / "lib" / "link").symlink_to(tmp_path / "private")
    write_files(main, {"lib/new": "added\n"})

    assert dfetch("diff", "lib")

    patch = (main / "lib.patch").read_text()
    assert "+added" in patch
    assert "secret" not in patch


def test_unreadable_untracked_directory_in_svn_is_reported(tmp_path, monkeypatch):
    """An incomplete patch should not go unnoticed."""

    def denied(path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(os, "scandir", denied)

    with pytest.raises(RuntimeError, match="Permission denied"):
        SvnRepo._files_below(str(tmp_path))


@pytest.fixture(name="private")
def _private(tmp_path):
    write_files(tmp_path / "private", {"file": "secret\n"})
    return tmp_path / "private"


def _add_links(lib, private):
    write_files(lib, {"new/file": "added\n"})
    for directory in (lib, lib / "new"):
        (directory / "file_link").symlink_to(private / "file")
        (directory / "dir_link").symlink_to(private)


@requires_svn
@pytest.mark.skipif(os.name == "nt", reason="Symlinks need extra rights on Windows")
def test_diff_does_not_follow_links_to_files_in_svn(tmp_path, monkeypatch, private):
    """This holds for links at any level in the project."""
    main = _vendored_in_svn(tmp_path, monkeypatch)
    _add_links(main / "lib", private)

    assert dfetch("diff", "lib")
    assert "+added" in (main / "lib.patch").read_text()
    assert "secret" not in (main / "lib.patch").read_text()


@pytest.mark.skipif(os.name == "nt", reason="Symlinks need extra rights on Windows")
def test_diff_does_not_follow_links_in_git(tmp_path, monkeypatch, private):
    """Git lists links to directories as if they are files."""
    _, main = _vendored(tmp_path, monkeypatch, {"a": "1\n"})
    _add_links(main / "lib", private)

    assert dfetch("diff", "lib")
    assert "+added" in (main / "lib.patch").read_text()
    assert "secret" not in (main / "lib.patch").read_text()


@pytest.mark.parametrize("name", ["é.txt", "b c.txt"])
@pytest.mark.parametrize("committed", [True, False])
def test_diff_of_special_file_names_can_be_applied(
    tmp_path, monkeypatch, name, committed
):
    """Changed and new files are restored by the patch, whatever their name is."""
    remote = git_commit(tmp_path / "remote", {name: "1\n"})
    entry = project("lib", remote, patch="lib.patch")
    main = git_superproject(tmp_path / "super", entry)
    monkeypatch.chdir(main)
    changed = {f"lib/{name}": "2\n", f"lib/new {name}": "3\n"}
    write_files(main, changed)
    if committed:
        git_commit(main)

    assert dfetch("diff", "lib")
    assert dfetch("update", "--force")

    assert {file: (main / file).read_text() for file in changed} == changed
    assert list_files(main / "lib") == sorted([name, f"new {name}"])


@pytest.mark.parametrize(
    "setting",
    [
        "diff.context=0",
        "diff.mnemonicPrefix=true",
        "diff.noprefix=true",
        "diff.renames=copies",
    ],
)
def test_diff_does_not_depend_on_git_settings(tmp_path, monkeypatch, setting):
    """The patch can be applied, whatever the user configured for ``git diff``."""
    content = "1\n2\n3\n4\n5\n"
    remote = git_commit(tmp_path / "remote", {"a": content})
    entry = project("lib", remote, patch="lib.patch")
    main = git_superproject(tmp_path / "super", entry)
    monkeypatch.chdir(main)
    changed = {"lib/a": content + "6\n", "lib/copy": content + "7\n"}
    git_commit(main, changed)
    git_setting(monkeypatch, setting)

    assert dfetch("diff", "lib")
    assert dfetch("update", "--force")

    assert "--- a/a\n+++ b/a\n" in (main / "lib.patch").read_text()
    assert {file: (main / file).read_text() for file in changed} == changed


def test_diff_has_the_real_content(tmp_path, monkeypatch):
    """A ``textconv`` filter is for reading a diff, not for applying it."""
    _, main = _vendored(tmp_path, monkeypatch, {"a": "one\n"})
    git_commit(main, {".gitattributes": "a diff=upper\n"})
    write_files(main, {"lib/a": "two\n"})
    git_setting(monkeypatch, "diff.upper.textconv=git hash-object")

    assert dfetch("diff", "lib")

    assert "-one\n+two\n" in (main / "lib.patch").read_text()
