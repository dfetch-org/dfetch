"""Tests for the ``dfetch add`` command."""

# mypy: ignore-errors
# flake8: noqa

import argparse
import os
import re
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

import pytest

from dfetch.commands.add import Add, _should_proceed_with_ignore, browse_tree
from dfetch.manifest.manifest import Manifest
from dfetch.manifest.project import ProjectEntry, ProjectEntryDict
from dfetch.manifest.remote import Remote
from dfetch.project import create_sub_project
from dfetch.terminal.tree_browser import TreeNode
from tests.manifest_mock import mock_manifest
from tests.workspace import dfetch, git_commit, project, write_manifest

# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------


def _make_project(name: str, destination: str = "") -> Mock:
    p = Mock(spec=ProjectEntry)
    p.name = name
    p.destination = destination or name
    return p


def _make_remote(name: str, url: str) -> Mock:
    r = Mock(spec=Remote)
    r.name = name
    r.url = url
    return r


def _make_args(
    remote_url: str,
    interactive: bool = False,
    name: str | None = None,
    dst: str | None = None,
    version: str | None = None,
    src: str | None = None,
    ignore: list[str] | None = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        remote_url=[remote_url],
        interactive=interactive,
        name=name,
        dst=dst,
        version=version,
        src=src,
        ignore=ignore,
    )


def _make_subproject(
    default_branch: str = "main",
    branches: list[str] | None = None,
    tags: list[str] | None = None,
) -> Mock:
    """Return a Mock SubProject with sensible defaults."""
    sp = Mock()
    sp.get_default_branch.return_value = default_branch
    sp.list_of_branches.return_value = (
        branches if branches is not None else [default_branch]
    )
    sp.list_of_tags.return_value = tags if tags is not None else []
    # browse_tree returns an empty ls_fn by default (no remote tree available)
    sp.browse_tree.return_value.__enter__ = Mock(return_value=lambda path="": [])
    sp.browse_tree.return_value.__exit__ = Mock(return_value=False)
    return sp


# ---------------------------------------------------------------------------
# Manifest.check_name_uniqueness
# ---------------------------------------------------------------------------


def test_check_name_uniqueness_raises_when_duplicate():
    m = Mock()
    existing = {"foo": Mock(), "bar": Mock()}
    m._find_doc_project.side_effect = lambda name: existing.get(name)
    with pytest.raises(ValueError, match="already exists"):
        Manifest.check_name_uniqueness(m, "foo")


def test_check_name_uniqueness_passes_for_new_name():
    m = Mock()
    m._find_doc_project.return_value = None
    Manifest.check_name_uniqueness(m, "bar")  # should not raise


def test_check_name_uniqueness_passes_for_empty_manifest():
    m = Mock()
    m._find_doc_project.return_value = None
    Manifest.check_name_uniqueness(m, "anything")


# ---------------------------------------------------------------------------
# Manifest.guess_destination
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "project_name, existing, expected",
    [
        # No existing projects → empty string
        ("new", [], ""),
        # Single existing project in a subdirectory → use parent dir
        ("new", [("ext/a", "ext/a")], "ext/new"),
        # Two projects under ext/ → ext/new
        ("new", [("ext/a", "ext/a"), ("ext/b", "ext/b")], "ext/new"),
        # Projects with no common prefix → empty string
        ("new", [("a/x", "a/x"), ("b/y", "b/y")], ""),
    ],
)
def test_guess_destination(project_name, existing, expected):
    m = Mock()
    m.projects = [_make_project(name, dst) for name, dst in existing]
    assert Manifest.guess_destination(m, project_name) == expected


# ---------------------------------------------------------------------------
# Manifest.find_remote_for_url
# ---------------------------------------------------------------------------


def test_determine_remote_returns_matching_remote():
    m = Mock()
    m.remotes = [
        _make_remote("github", "https://github.com/"),
        _make_remote("gitlab", "https://gitlab.com/"),
    ]
    result = Manifest.find_remote_for_url(m, "https://github.com/myorg/myrepo.git")
    assert result is not None
    assert result.name == "github"


def test_determine_remote_returns_none_when_no_match():
    m = Mock()
    m.remotes = [_make_remote("github", "https://github.com/")]
    result = Manifest.find_remote_for_url(m, "https://bitbucket.org/myorg/myrepo.git")
    assert result is None


def test_determine_remote_returns_none_for_empty_remotes():
    m = Mock()
    m.remotes = []
    result = Manifest.find_remote_for_url(m, "https://github.com/myorg/myrepo.git")
    assert result is None


# ---------------------------------------------------------------------------
# Add command – non-interactive
# ---------------------------------------------------------------------------


def test_add_command_non_interactive_appends_entry():
    """Non-interactive add appends the entry to the manifest without any prompts."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest(
        [{"name": "ext/existing"}], path="/some/dfetch.yaml"
    )
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main"], ["v1.0"])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            Add()(_make_args("https://github.com/org/myrepo.git"))

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "myrepo"
    assert entry.branch == "main"


def test_add_command_non_interactive_field_overrides():
    """CLI field overrides are used directly in non-interactive mode."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main", "dev"], ["v1.0"])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            Add()(
                _make_args(
                    "https://github.com/org/myrepo.git",
                    name="custom-name",
                    dst="ext/custom",
                    version="v1.0",
                    src="lib",
                    ignore=["docs", "tests"],
                )
            )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "custom-name"
    assert entry.destination == "ext/custom"
    assert entry.tag == "v1.0"
    assert entry.source == "lib"
    assert entry.ignore == ["docs", "tests"]


def test_add_command_suffixes_duplicate_name():
    """Non-interactive add with a clashing name must append a numbered suffix."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest(
        [{"name": "myrepo"}], path="/some/dfetch.yaml"
    )
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            Add()(_make_args("https://github.com/org/myrepo.git"))

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "myrepo-1"


# ---------------------------------------------------------------------------
# Add command – interactive mode
# ---------------------------------------------------------------------------


def test_add_command_interactive_branch():
    """Interactive mode: typing a branch name appends entry with that branch."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main", "dev"], ["v1.0"])

    # Prompts: name, dst, version, src, ignore (text fallback, non-TTY)
    prompt_answers = iter(["myrepo", "libs/myrepo", "dev", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "myrepo"
    assert entry.branch == "dev"
    assert entry.destination == "libs/myrepo"


def test_add_command_interactive_branch_by_number():
    """Interactive mode: picking a branch by number selects it correctly."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main", "dev"], [])

    # "2" selects the second option in the pick list (dev).
    prompt_answers = iter(["myrepo", "myrepo", "2", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.branch == "dev"


def test_add_command_interactive_tag():
    """Interactive mode: typing a tag name appends entry with tag set."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main"], ["v1.0", "v2.0"])

    # version prompt: type the tag name directly.
    prompt_answers = iter(["myrepo", "myrepo", "v2.0", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.tag == "v2.0"
    assert entry.branch == ""


def test_add_command_interactive_abort():
    """Interactive mode: declining confirmation does not append."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    prompt_answers = iter(["myrepo", "myrepo", "main", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch("dfetch.commands.add.Confirm.ask", return_value=False):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_not_called()
    fake_superproject.manifest.dump.assert_not_called()


def test_add_command_interactive_with_src():
    """Interactive mode: providing a src path includes it in the entry."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    # Prompts: name, dst, version, src, ignore
    answers = iter(["myrepo", "myrepo", "main", "include/", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.source == "include/"


def test_add_command_interactive_with_ignore():
    """Interactive mode: providing ignore paths includes them in the entry."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    # Prompts: name, dst, version, src (empty), ignore (comma-separated)
    answers = iter(["myrepo", "myrepo", "main", "", "tests, docs"])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert list(entry.ignore) == ["tests", "docs"]


def test_add_command_interactive_run_update():
    """Interactive mode: confirming update calls the Update command."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    prompt_answers = iter(["myrepo", "myrepo", "main", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch("dfetch.commands.add.Confirm.ask", side_effect=[True, True]):
                    with patch("dfetch.commands.update.Update.__call__") as mock_update:
                        Add()(
                            _make_args(
                                "https://github.com/org/myrepo.git",
                                interactive=True,
                            )
                        )

    mock_update.assert_called_once()


# ---------------------------------------------------------------------------
# Add command – interactive mode with CLI overrides
# ---------------------------------------------------------------------------


def test_add_command_interactive_with_overrides():
    """CLI overrides skip their corresponding interactive prompts."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main", "dev"], ["v2.0"])

    # Only src and ignore prompts should be reached; name, dst, version are overridden.
    prompt_answers = iter(["", ""])  # src="", ignore=""

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(prompt_answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                            name="overridden-name",
                            dst="ext/overridden",
                            version="dev",
                        )
                    )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "overridden-name"
    assert entry.destination == "ext/overridden"
    assert entry.branch == "dev"


def test_add_command_interactive_with_all_overrides():
    """All CLI overrides skip all interactive prompts."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject("main", ["main"], ["v2.0"])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
            ) as mock_prompt:
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(
                        _make_args(
                            "https://github.com/org/myrepo.git",
                            interactive=True,
                            name="mylib",
                            dst="ext/mylib",
                            version="v2.0",
                            src="lib/core",
                            ignore=["docs"],
                        )
                    )

    mock_prompt.assert_not_called()
    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "mylib"
    assert entry.destination == "ext/mylib"
    assert entry.tag == "v2.0"
    assert entry.source == "lib/core"
    assert entry.ignore == ["docs"]


# ---------------------------------------------------------------------------
# Add command – interactive mode (SVN)
# ---------------------------------------------------------------------------

_SVN_URL = "svn://example.com/myrepo"


def _make_svn_subproject(
    branches: list[str] | None = None,
    tags: list[str] | None = None,
) -> Mock:
    """Return a Mock SVN SubProject with ``trunk`` as default branch."""
    all_branches = branches if branches is not None else ["trunk"]
    return _make_subproject(
        default_branch="trunk",
        branches=all_branches,
        tags=tags if tags is not None else [],
    )


def test_add_command_interactive_svn_trunk():
    """SVN interactive add: accepting the default trunk branch."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_svn_subproject()

    # Prompts: name, dst, version (trunk), src, ignore
    answers = iter(["myrepo", "myrepo", "trunk", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(_make_args(_SVN_URL, interactive=True))

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.name == "myrepo"
    assert entry.branch == "trunk"


def test_add_command_interactive_svn_custom_branch():
    """SVN interactive add: selecting a branch from ``branches/``."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_svn_subproject(branches=["trunk", "feature-x"])

    # Prompts: name, dst, version (feature-x), src, ignore
    answers = iter(["myrepo", "myrepo", "feature-x", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(_make_args(_SVN_URL, interactive=True))

    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.branch == "feature-x"


def test_add_command_interactive_svn_tag():
    """SVN interactive add: selecting a tag."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_svn_subproject(tags=["v1.0", "v2.0"])

    # Prompts: name, dst, version (v2.0 by name), src, ignore
    answers = iter(["myrepo", "myrepo", "v2.0", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(_make_args(_SVN_URL, interactive=True))

    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.tag == "v2.0"
    assert entry.branch == ""


def test_add_command_interactive_svn_branch_by_number():
    """SVN interactive add: selecting a branch by its number in the pick list."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    # choices order: trunk (default, index 1), feature-x (index 2)
    fake_subproject = _make_svn_subproject(branches=["trunk", "feature-x"])

    answers = iter(["myrepo", "myrepo", "2", "", ""])

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            with patch(
                "dfetch.commands.add.Prompt.ask",
                side_effect=lambda *a, **kw: next(answers),
            ):
                with patch(
                    "dfetch.commands.add.Confirm.ask", side_effect=[True, False]
                ):
                    Add()(_make_args(_SVN_URL, interactive=True))

    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.branch == "feature-x"


def test_add_command_non_interactive_svn():
    """SVN non-interactive add defaults to trunk."""
    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = []
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_svn_subproject()

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            Add()(_make_args(_SVN_URL))

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    assert entry.branch == "trunk"


# ---------------------------------------------------------------------------
# Add command – remote matching
# ---------------------------------------------------------------------------


def test_add_command_matches_existing_remote():
    """When the URL matches a known remote, the entry uses repo-path."""
    fake_remote = MagicMock()
    fake_remote.name = "github"
    fake_remote.url = "https://github.com/"

    fake_superproject = Mock()
    fake_superproject.manifest = mock_manifest([], path="/some/dfetch.yaml")
    fake_superproject.manifest.remotes = [fake_remote]
    fake_superproject.root_directory = Path("/some")

    fake_subproject = _make_subproject()

    with patch(
        "dfetch.commands.add.create_super_project", return_value=fake_superproject
    ):
        with patch(
            "dfetch.commands.add.create_sub_project", return_value=fake_subproject
        ):
            Add()(
                _make_args(
                    "https://github.com/org/myrepo.git",
                )
            )

    fake_superproject.manifest.append_project_entry.assert_called_once()
    fake_superproject.manifest.dump.assert_called_once()
    entry: ProjectEntry = fake_superproject.manifest.append_project_entry.call_args[0][
        0
    ]
    yaml_data = entry.as_yaml()
    assert yaml_data.get("remote") == "github"
    assert "org/myrepo" in yaml_data.get("repo-path", "")
    assert "url" not in yaml_data


# ---------------------------------------------------------------------------
# CLI menu creation
# ---------------------------------------------------------------------------


def test_add_create_menu():
    import argparse

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    Add.create_menu(subparsers)
    parsed = parser.parse_args(["add", "https://example.com/repo.git"])
    assert parsed.remote_url == ["https://example.com/repo.git"]
    assert not hasattr(parsed, "force")
    assert parsed.name is None
    assert parsed.dst is None
    assert parsed.version is None
    assert parsed.src is None
    assert parsed.ignore is None


def test_add_create_menu_field_overrides():
    import argparse

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    Add.create_menu(subparsers)
    parsed = parser.parse_args(
        [
            "add",
            "https://example.com/repo.git",
            "--name",
            "mylib",
            "--dst",
            "ext/mylib",
            "--version",
            "v2.0",
            "--src",
            "lib",
            "--ignore",
            "docs",
            "tests",
        ]
    )
    assert parsed.name == "mylib"
    assert parsed.dst == "ext/mylib"
    assert parsed.version == "v2.0"
    assert parsed.src == "lib"
    assert parsed.ignore == ["docs", "tests"]


def test_add_create_menu_interactive_flag():
    import argparse

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    Add.create_menu(subparsers)
    parsed = parser.parse_args(["add", "-i", "https://example.com/repo.git"])
    assert parsed.interactive is True


# ---------------------------------------------------------------------------
# Regressions on real repositories
# ---------------------------------------------------------------------------


@pytest.fixture(name="workspace")
def _workspace(tmp_path, monkeypatch):
    git_commit(tmp_path / "lib", {"a": "1"})
    url = (tmp_path / "lib").as_uri()
    write_manifest(
        tmp_path / "super",
        project("lib", url, dst="ext/lib"),
        project("other", url, dst="ext/other"),
    )
    monkeypatch.chdir(tmp_path / "super")
    return url


@pytest.mark.parametrize(
    "args",
    [
        ["--name", "lib"],
        ["--dst", "../outside"],
        ["--dst", "ext/other"],
        ["--name", "lib/sub"],
        ["--dst", "ext"],
    ],
    ids=[
        "duplicate name",
        "dst outside of project",
        "dst in use",
        "dst in other project",
        "dst around other project",
    ],
)
def test_add_rejects_what_makes_the_manifest_unusable(workspace, args):
    """The manifest is left alone when the given fields are not usable."""
    before = Path("dfetch.yaml").read_text()

    assert not dfetch("add", workspace, *args)
    assert Path("dfetch.yaml").read_text() == before


def test_add_same_remote_twice_gets_its_own_destination(workspace):
    """The guessed destination follows the name that was made unique."""
    assert dfetch("add", workspace)

    destinations = re.findall(r"dst: (\S+)", Path("dfetch.yaml").read_text())
    assert len(destinations) == 3
    assert len(set(destinations)) == 3


def test_selection_in_collapsed_directory_is_not_empty():
    """What is selected doesn't depend on what is visible."""
    selected = TreeNode(name="a", path="d/a", is_dir=False, depth=1, selected=True)
    collapsed = TreeNode(
        name="d", path="d", is_dir=True, depth=0, collapsed_nodes=[selected]
    )

    with patch("dfetch.commands.add.Confirm.ask", return_value=False):
        assert _should_proceed_with_ignore([collapsed])


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file names")
def test_browse_tree_escapes_control_characters(tmp_path):
    """The content of a remote repository can't be trusted."""
    name = "\x1b[2Jé.txt"
    remote = git_commit(tmp_path / "remote", {name: "1"})
    subproject = create_sub_project(ProjectEntry({"name": "x", "url": str(remote)}))

    with browse_tree(subproject, "main") as ls:
        entry = ls("")[1]

    assert entry.display == "\\x1b[2Jé.txt"
    assert entry.value == name


@pytest.mark.parametrize("name", ["@scope/lib", "C#", "a&b", "a: b", "- lib", "50%"])
def test_add_accepts_any_name_that_fits_in_a_manifest(workspace, name):
    """Special characters are quoted, so the project can be used like any other."""
    assert dfetch("add", workspace, "--name", name, "--dst", "ext/special")

    assert dfetch("validate")
    assert dfetch("update", name)


def test_add_rejects_control_characters_in_name(workspace):
    """The manifest can't contain these."""
    before = Path("dfetch.yaml").read_text()

    assert not dfetch("add", workspace, "--name", "a\x07b")
    assert Path("dfetch.yaml").read_text() == before
