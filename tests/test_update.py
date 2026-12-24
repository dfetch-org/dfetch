"""Test the check command."""

# mypy: ignore-errors
# flake8: noqa

import argparse
import logging
import tarfile
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import pytest

from dfetch.commands.update import Update
from dfetch.manifest.project import ProjectEntry
from dfetch.project.svnsubproject import SvnSubProject
from dfetch.util.util import safe_rm
from dfetch.vcs.git_submodule import move_src_folder_up
from tests.manifest_mock import mock_manifest
from tests.workspace import (
    dfetch,
    git_commit,
    git_superproject,
    list_files,
    project,
    requires_svn,
    sh,
    svn_repo,
    write_files,
    write_manifest,
)

DEFAULT_ARGS = argparse.Namespace(no_recommendations=False)
DEFAULT_ARGS.force = False
DEFAULT_ARGS.projects = []


@pytest.mark.parametrize(
    "name, projects",
    [
        ("empty", []),
        ("single_project", [{"name": "my_project"}]),
        ("two_projects", [{"name": "first"}, {"name": "second"}]),
    ],
)
def test_update(name, projects):
    update = Update()

    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest(projects)
    fake_superproject.root_directory = Path("/tmp")

    with patch(
        "dfetch.commands.update.create_super_project", return_value=fake_superproject
    ):
        with patch("dfetch.manifest.parse.get_submanifests") as mocked_get_submanifests:
            with patch("dfetch.project.create_sub_project") as mocked_create:
                with patch("os.path.exists"):
                    with patch("dfetch.commands.update.in_directory"):
                        with patch("dfetch.commands.update.Update._check_destination"):
                            mocked_get_submanifests.return_value = []

                            update(DEFAULT_ARGS)

                            for _ in projects:
                                mocked_create.return_value.update.assert_called()


def test_forced_update():
    update = Update()

    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([{"name": "some_project"}])
    fake_superproject.root_directory = Path("/tmp")
    fake_superproject.ignored_files.return_value = []

    with patch(
        "dfetch.commands.update.create_super_project", return_value=fake_superproject
    ):
        with patch("dfetch.manifest.parse.get_submanifests") as mocked_get_submanifests:
            with patch("dfetch.project.create_sub_project") as mocked_create:
                with patch("os.path.exists"):
                    with patch("dfetch.commands.update.in_directory"):
                        with patch("dfetch.commands.update.Update._check_destination"):
                            mocked_get_submanifests.return_value = []

                            args = argparse.Namespace(
                                no_recommendations=False,
                                force=True,
                                projects=[],
                            )

                            update(args)
                            mocked_create.return_value.update.assert_called_once_with(
                                force=True,
                                ignored_files_callback=ANY,
                                eol_preferences_callback=ANY,
                            )

                            cb = mocked_create.return_value.update.call_args.kwargs[
                                "ignored_files_callback"
                            ]
                            cb()
                            fake_superproject.ignored_files.assert_called_once_with(
                                "some_dest"
                            )


def test_create_menu():
    subparsers = argparse.ArgumentParser().add_subparsers()

    Update.create_menu(subparsers)

    assert "update" in subparsers.choices

    options = [
        ["-h", "--help"],
        ["-f", "--force"],
        ["-N", "--no-recommendations"],
    ]

    for action, expected_options in zip(
        [
            action
            for action in subparsers.choices["update"]._actions
            if action.option_strings
        ],
        options,
        # strict=True,
    ):
        assert action.option_strings == expected_options


@pytest.mark.parametrize(
    "name, real_path",
    [
        ("basic", "/somewhere"),
        ("root", "/"),
    ],
)
def test_check_path_traversal(name, real_path):
    with pytest.raises(RuntimeError):
        Update._check_path_traversal(
            ProjectEntry.from_yaml({"name": "a"}), real_path, "/somewhere/somewhere"
        )


@pytest.mark.parametrize(
    "name, real_path, destinations",
    [
        ("duplicate", "/somewhere", ["/somewhere", "/somewhere"]),
        ("sub-folder", "/somewhere", ["/somewhere/sub", "/somewhere"]),
        ("sub-folders", "/somewhere", ["/somewhere/sub/sub", "/somewhere/sub"]),
    ],
)
def test_check_overlapping_destinations(name, real_path, destinations):
    with pytest.raises(RuntimeError):
        Update._check_overlapping_destination(
            ProjectEntry.from_yaml({"name": "a"}), destinations, real_path
        )


@pytest.mark.parametrize(
    "name, real_path, destinations",
    [
        (
            "sub-folder",
            "/somewhere/sub",
            ["/somewhere/sub", "/somewhere/sub1", "/somewhere/sub2"],
        ),
        (
            "sub-folders",
            "/somewhere/sub1",
            ["/somewhere/sub1", "/somewhere/sub/sub1", "/somewhere/sub2"],
        ),
    ],
)
def test_check_non_overlapping_destinations(name, real_path, destinations):
    Update._check_overlapping_destination(
        ProjectEntry.from_yaml({"name": "a"}), destinations, real_path
    )


# ---------------------------------------------------------------------------
# Regressions on real repositories
# ---------------------------------------------------------------------------


@pytest.fixture(name="remote")
def _remote(tmp_path):
    return git_commit(tmp_path / "remote", {"a": "1"})


def test_failing_project_does_not_stop_the_others(tmp_path, monkeypatch, remote):
    """The remaining projects are still fetched if one of them fails."""
    main = tmp_path / "super"
    write_manifest(main, project("bad", remote, branch="nope"), project("ok", remote))
    monkeypatch.chdir(main)

    assert not dfetch("update")
    assert list_files(main / "ok") == ["a"]


def test_failed_update_keeps_the_vendored_copy(tmp_path, monkeypatch, remote):
    """A typo in the manifest should not cost you the files you had."""
    main = git_superproject(tmp_path / "super", project("lib", remote))
    write_manifest(main, project("lib", remote, branch="nope"))
    monkeypatch.chdir(main)

    assert not dfetch("update")
    assert list_files(main / "lib") == ["a"]
    assert sorted(path.name for path in main.iterdir()) == [
        ".git",
        "dfetch.yaml",
        "lib",
    ]


def test_overlap_is_detected_from_parent_directory(tmp_path, monkeypatch, remote):
    """Destinations are relative to the manifest, not to the current directory."""
    parent = tmp_path / "parent"
    # Seen from the parent directory "sub" would seem to contain the other project
    write_manifest(parent / "sub", project("sub", remote), project("b", remote))
    monkeypatch.chdir(parent)

    assert dfetch("update")
    assert list_files(parent / "sub") == ["b/a", "dfetch.yaml", "sub/a"]


def test_glob_as_src_of_archive(tmp_path, monkeypatch):
    """The documented glob in ``src:`` works for archives as well."""
    archive = tmp_path / "a.tar.gz"
    write_files(tmp_path / "pkg", {"src/a.c": "1", "src/b.h": "2", "LICENSE": "l"})
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "pkg", "pkg")
    main = tmp_path / "super"
    entry = project("lib", archive.as_uri(), vcs="archive", src='"src/*.h"')
    write_manifest(main, entry)
    monkeypatch.chdir(main)

    assert dfetch("update")
    assert list_files(main / "lib") == ["LICENSE", "b.h"]


@requires_svn
def test_removed_single_file_is_fetched_again(tmp_path, monkeypatch):
    """The metadata next to a single file doesn't mean the file is there."""
    url = svn_repo(tmp_path / "remote", {"d/a.h": "1"})
    main = tmp_path / "super"
    write_manifest(main, project("a.h", url, src="d/a.h", dst="ext/a.h"))
    monkeypatch.chdir(main)
    assert dfetch("update")
    (main / "ext" / "a.h").unlink()

    assert dfetch("update")
    assert list_files(main / "ext") == ["a.h"]


def test_failed_update_with_trailing_slash_in_destination(
    tmp_path, monkeypatch, remote
):
    """The files are restored where they were, however the destination is written."""
    main = git_superproject(tmp_path / "super", project("lib", remote, dst="lib/"))
    write_manifest(main, project("lib", remote, dst="lib/", branch="nope"))
    monkeypatch.chdir(main)

    assert not dfetch("update")
    assert list_files(main / "lib") == ["a"]


def test_failed_restore_keeps_the_backup(tmp_path, monkeypatch, remote):
    """The only copy of the files is never removed."""
    main = git_superproject(tmp_path / "super", project("lib", remote))
    write_manifest(main, project("lib", remote, branch="nope"))
    monkeypatch.chdir(main)

    def locked_destination(path, *args, **kwargs):
        if str(path) == "lib":
            raise RuntimeError("File or directory in use")
        safe_rm(path, *args, **kwargs)

    with patch("dfetch.project.subproject.safe_rm", side_effect=locked_destination):
        assert not dfetch("update")

    assert len(list(main.glob(".dfetch-*/lib/a"))) == 1


def test_leftover_backup_does_not_interrupt_update(tmp_path, monkeypatch, remote):
    """The new files are there, so the update can be finished."""
    main = git_superproject(tmp_path / "super", project("lib", remote))
    sha = sh("git", "rev-parse", "HEAD", cwd=git_commit(remote, {"a": "2"})).strip()
    monkeypatch.chdir(main)

    def locked_backup(path, *args, **kwargs):
        if ".dfetch-" in str(path):
            raise RuntimeError("File or directory in use")
        safe_rm(path, *args, **kwargs)

    with patch("dfetch.project.subproject.safe_rm", side_effect=locked_backup):
        assert dfetch("update")

    assert sha in (main / "lib" / ".dfetch_data.yaml").read_text()


@requires_svn
def test_single_file_in_root_of_superproject(tmp_path, monkeypatch):
    """All commands work and the license of the superproject is left alone."""
    url = svn_repo(tmp_path / "remote", {"d/a.h": "1\n", "LICENSE": "theirs"})
    main = tmp_path / "super"
    write_files(main, {"LICENSE": "ours"})
    write_manifest(main, project("lib", url, src="d/a.h", dst="a.h", vcs="svn"))
    git_commit(main)
    monkeypatch.chdir(main)

    assert dfetch("update")
    git_commit(main)
    assert dfetch("update", "--force")
    assert dfetch("check")
    assert dfetch("report")
    write_files(main, {"a.h": "2\n"})
    assert dfetch("diff", "lib")

    assert (main / "LICENSE").read_text() == "ours"
    assert "+2" in (main / "lib.patch").read_text()


@requires_svn
def test_single_file_in_root_brings_its_license(tmp_path, monkeypatch):
    """There is no license yet that could be replaced."""
    url = svn_repo(tmp_path / "remote", {"d/a.h": "1\n", "LICENSE": "theirs"})
    main = tmp_path / "super"
    write_manifest(main, project("lib", url, src="d/a.h", dst="a.h", vcs="svn"))
    git_commit(main)
    monkeypatch.chdir(main)

    assert dfetch("update")
    assert (main / "LICENSE").read_text() == "theirs"


@pytest.mark.parametrize(
    "warn",
    [
        lambda remote: move_src_folder_up(remote, "missing"),
        lambda remote: move_src_folder_up(remote, "/absolute"),
        lambda remote: SvnSubProject(
            ProjectEntry({"name": "lib", "url": remote, "dst": "a.h"})
        )._export_license(remote, "LICENSE", "1", ""),
    ],
    ids=["src without matches", "absolute src", "existing license"],
)
def test_warnings_do_not_show_passwords(tmp_path, monkeypatch, caplog, warn):
    """The output often ends up in the logs of a CI server."""
    write_files(tmp_path, {"LICENSE": "ours"})
    monkeypatch.chdir(tmp_path)

    with patch.object(logging.getLogger("dfetch"), "propagate", True):
        warn("https://user:secret@example.com/repo")

    assert "example.com/repo" in caplog.text
    assert "secret" not in caplog.text
