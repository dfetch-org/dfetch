"""Test the check command."""

# mypy: ignore-errors
# flake8: noqa

import argparse
import json
import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from dfetch.commands.check import Check
from tests.manifest_mock import mock_manifest
from tests.workspace import dfetch, git_commit, git_superproject, project, write_files

DEFAULT_ARGS = argparse.Namespace(
    no_recommendations=False, jenkins_json=None, sarif=None, code_climate=None
)
DEFAULT_ARGS.projects = []


@pytest.mark.parametrize(
    "name, projects",
    [
        ("empty", []),
        ("single_project", [{"name": "my_project"}]),
        ("two_projects", [{"name": "first"}, {"name": "second"}]),
    ],
)
def test_check(name, projects):
    check = Check()

    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest(projects)
    fake_superproject.root_directory = Path("/tmp")

    with patch(
        "dfetch.commands.check.create_super_project", return_value=fake_superproject
    ):
        with patch("dfetch.manifest.parse.get_submanifests") as mocked_get_submanifests:
            with patch("dfetch.project.create_sub_project") as mocked_create:
                with patch("os.path.exists"):
                    with patch("dfetch.commands.check.in_directory"):
                        with patch("dfetch.commands.check.CheckStdoutReporter"):
                            mocked_get_submanifests.return_value = []

                            check(DEFAULT_ARGS)

                            for _ in projects:
                                mocked_create.return_value.check_for_update.assert_called()


# ---------------------------------------------------------------------------
# Regressions on real repositories
# ---------------------------------------------------------------------------


def test_ignored_file_in_subdirectory_is_no_local_change(tmp_path, monkeypatch):
    """Build artifacts that git ignores don't count as local changes."""
    remote = git_commit(tmp_path / "remote", {"sub/a.c": "1"})
    main = git_superproject(tmp_path / "super", project("lib", remote))
    write_files(main, {".gitignore": "*.o\n", "lib/sub/a.o": "binary"})
    monkeypatch.chdir(main)

    assert dfetch("check", "--sarif", "out.sarif")

    assert "local-changes" not in _reported_rules(main / "out.sarif")


def test_local_change_in_subdirectory_is_reported(tmp_path, monkeypatch):
    """Counterpart of the above, a real change is found."""
    remote = git_commit(tmp_path / "remote", {"sub/a.c": "1"})
    main = git_superproject(tmp_path / "super", project("lib", remote))
    write_files(main, {"lib/sub/a.c": "changed"})
    monkeypatch.chdir(main)

    dfetch("check", "--sarif", "out.sarif")

    assert "local-changes" in _reported_rules(main / "out.sarif")


def _reported_rules(report):
    results = json.loads(report.read_text())["runs"][0]["results"]
    return " ".join(result["ruleId"] for result in results)


@pytest.mark.skipif(sys.platform != "linux", reason="Needs any byte in file names")
def test_file_name_that_is_not_utf8(tmp_path, monkeypatch):
    """Git on Linux allows any byte in a file name."""
    remote = git_commit(tmp_path / "remote", {os.fsdecode(b"\xe9.txt"): "1"})
    main = git_superproject(tmp_path / "super", project("lib", remote))
    monkeypatch.chdir(main)

    assert dfetch("check")
