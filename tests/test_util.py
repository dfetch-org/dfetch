"""Unit tests for dfetch.util.util."""

# mypy: ignore-errors
# flake8: noqa

from unittest.mock import patch

import pytest

from dfetch.util.util import (
    copy_src_subset,
    glob_within_root,
    hash_directory,
    legacy_hash_directory,
    prune_files_by_pattern,
    strip_glob_prefix,
)

# ---------------------------------------------------------------------------
# copy_src_subset – path-traversal protection
# ---------------------------------------------------------------------------


def test_copy_src_subset_copies_file(tmp_path):
    src_root = tmp_path / "src"
    src_root.mkdir()
    (src_root / "lib.h").write_text("content")
    dest = tmp_path / "dest"
    dest.mkdir()

    copy_src_subset(str(src_root), str(dest), "lib.h", keep_licenses=False)

    assert (dest / "lib.h").read_text() == "content"


def test_copy_src_subset_copies_directory(tmp_path):
    src_root = tmp_path / "src"
    src_root.mkdir()
    sub = src_root / "subdir"
    sub.mkdir()
    (sub / "a.c").write_text("code")
    dest = tmp_path / "dest"
    dest.mkdir()

    copy_src_subset(str(src_root), str(dest), "subdir", keep_licenses=False)

    assert (dest / "a.c").read_text() == "code"


@pytest.mark.parametrize(
    "evil_src",
    [
        "../outside.txt",
        "../../etc/passwd",
        "/etc/passwd",
    ],
)
def test_copy_src_subset_rejects_path_traversal(tmp_path, evil_src):
    src_root = tmp_path / "src"
    src_root.mkdir()
    dest = tmp_path / "dest"
    dest.mkdir()

    with pytest.raises(RuntimeError):
        copy_src_subset(str(src_root), str(dest), evil_src, keep_licenses=False)


# ---------------------------------------------------------------------------
# hash_directory – determinism
# ---------------------------------------------------------------------------


def test_hash_directory_is_deterministic(tmp_path):
    """hash_directory must return the same value on repeated calls."""
    d = tmp_path / "proj"
    d.mkdir()
    (d / "a.c").write_text("int main(){}")
    (d / "b.h").write_text("#pragma once")
    sub = d / "src"
    sub.mkdir()
    (sub / "util.c").write_text("void util(){}")

    assert hash_directory(str(d), None) == hash_directory(str(d), None)


def test_hash_directory_differs_when_file_content_changes(tmp_path):
    """Modifying a file must produce a different hash."""
    d = tmp_path / "proj"
    d.mkdir()
    f = d / "file.txt"
    f.write_text("original")

    h1 = hash_directory(str(d), None)
    f.write_text("modified")
    h2 = hash_directory(str(d), None)

    assert h1 != h2


def test_hash_directory_skiplist_excludes_file(tmp_path):
    """Files listed in skiplist must not contribute to the hash."""
    d = tmp_path / "proj"
    d.mkdir()
    (d / "tracked.txt").write_text("data")
    (d / "ignored.txt").write_text("ignored data")

    h_with_skip = hash_directory(str(d), ["ignored.txt"])
    (d / "ignored.txt").write_text("changed ignored data")
    h_with_skip2 = hash_directory(str(d), ["ignored.txt"])

    assert h_with_skip == h_with_skip2


# ---------------------------------------------------------------------------
# prune_files_by_pattern – delete-order safety
# ---------------------------------------------------------------------------


def test_prune_removes_matched_file(tmp_path):
    (tmp_path / "remove_me.txt").write_text("gone")
    prune_files_by_pattern(str(tmp_path), ["remove_me.txt"])
    assert not (tmp_path / "remove_me.txt").exists()


def test_prune_parent_and_child_both_matched_no_error(tmp_path):
    """When a dir and a file inside it both match, removal must not raise.

    Before the fix, removing the parent first left the child path pointing at a
    non-existent location; the subsequent safe_rm call then raised
    FileNotFoundError.
    """
    src = tmp_path / "src"
    src.mkdir()
    (src / "main.c").write_text("int main(){}")

    # "src" matches the directory; "main.c" matches the child inside it.
    prune_files_by_pattern(str(tmp_path), ["src", "main.c"])

    assert not src.exists()


def test_prune_preserves_license_file(tmp_path):
    """License files must survive even when they match a removal pattern."""
    (tmp_path / "LICENSE").write_text("MIT")
    (tmp_path / "delete_me.txt").write_text("gone")

    prune_files_by_pattern(str(tmp_path), ["LICENSE", "delete_me.txt"])

    assert (tmp_path / "LICENSE").exists()
    assert not (tmp_path / "delete_me.txt").exists()


def test_prune_skips_already_removed_paths(tmp_path):
    """Paths that no longer exist after a parent removal are silently skipped."""
    parent = tmp_path / "libs"
    parent.mkdir()
    child = parent / "lib.a"
    child.write_text("binary")
    unrelated = tmp_path / "readme.txt"
    unrelated.write_text("keep")

    # Both "libs" (directory) and "libs/lib.a" (child) match; no exception expected.
    prune_files_by_pattern(str(tmp_path), ["libs", "lib.a"])

    assert not parent.exists()
    assert unrelated.exists()


# ---------------------------------------------------------------------------
# strip_glob_prefix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path, pattern, expected",
    [
        # Wildcard prefix stripped
        ("some_dir_a/ext/lib", "some_dir_*", "ext/lib"),
        # Multi-level pattern with wildcard
        ("SomeFolder/SomeSubFolder/file.c", "SomeFolder/Some*", "file.c"),
        # Exact (no-wildcard) prefix stripped
        ("pkg/sub/module", "pkg", "sub/module"),
        # Path does not match pattern — returned unchanged
        ("unrelated/path", "pkg", "unrelated/path"),
        # Path too shallow to have anything beyond the pattern — returned unchanged
        ("some_dir_a", "some_dir_*", "some_dir_a"),
    ],
)
def test_strip_glob_prefix(path, pattern, expected):
    assert strip_glob_prefix(path, pattern) == expected


# ---------------------------------------------------------------------------
# glob_within_root
# ---------------------------------------------------------------------------


def test_glob_within_root_returns_safe_paths(tmp_path):
    """Files inside the root are returned as safe."""
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "b.txt").write_text("x")

    safe, escaped = glob_within_root(str(tmp_path / "*.txt"), tmp_path)

    assert sorted(safe) == sorted([str(tmp_path / "a.txt"), str(tmp_path / "b.txt")])
    assert escaped == []


def test_glob_within_root_rejects_escaped_paths(tmp_path, tmp_path_factory):
    """Paths that resolve outside the root are returned in the escaped list."""
    outside = tmp_path_factory.mktemp("outside_glob_test")
    (outside / "secret.txt").write_text("data")

    from unittest.mock import patch

    with patch(
        "dfetch.util.util.glob.glob", return_value=[str(outside / "secret.txt")]
    ):
        safe, escaped = glob_within_root(str(outside / "*.txt"), tmp_path)

    assert safe == []
    assert escaped == [str(outside / "secret.txt")]


def test_glob_within_root_empty_pattern(tmp_path):
    """A pattern that matches nothing returns two empty lists."""
    safe, escaped = glob_within_root(str(tmp_path / "nonexistent_*.xyz"), tmp_path)

    assert safe == []
    assert escaped == []


# ---------------------------------------------------------------------------
# hash_directory / copy_src_subset - regressions
# ---------------------------------------------------------------------------


def _fill(root, names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"content of {name}")


def test_hash_directory_does_not_depend_on_listing_order(tmp_path):
    """File systems list files in any order, the hash should not depend on it."""
    _fill(tmp_path, ["a", "b", "c"])
    in_order = [(str(tmp_path), [], ["a", "b", "c"])]
    reversed_order = [(str(tmp_path), [], ["c", "b", "a"])]

    with patch("dfetch.util.util.os.walk", return_value=in_order):
        first = hash_directory(str(tmp_path), None)
    with patch("dfetch.util.util.os.walk", return_value=reversed_order):
        second = hash_directory(str(tmp_path), None)

    assert first == second


@pytest.mark.parametrize("ignored", ["sub/ignored.o", "sub/build"])
def test_hash_directory_skips_nested_entries(tmp_path, ignored):
    """Ignored files and directories are given relative to the hashed directory."""
    _fill(tmp_path, ["a", "sub/b"])
    before = hash_directory(str(tmp_path), [ignored])
    _fill(tmp_path, [ignored if ignored.endswith(".o") else f"{ignored}/out"])

    assert hash_directory(str(tmp_path), [ignored]) == before


def test_hash_directory_only_skips_the_given_path(tmp_path):
    """A file with the same name in another directory still counts."""
    _fill(tmp_path, ["a", "sub/a"])
    before = hash_directory(str(tmp_path), ["a"])
    (tmp_path / "sub" / "a").write_text("changed")

    assert hash_directory(str(tmp_path), ["a"]) != before


def test_hash_directory_detects_change_in_single_file(tmp_path):
    """A project can consist of a single file."""
    file = tmp_path / "a.h"
    file.write_text("before")
    before = hash_directory(str(file), None)
    file.write_text("after")

    assert hash_directory(str(file), None) != before


def test_legacy_hash_directory_matches_older_releases(tmp_path):
    """Metadata written by Dfetch 0.14 has hashes that should still be recognised."""
    # Older releases skipped every file with the given name, not only the one in the root
    _fill(tmp_path, ["a", "sub/a", "sub/b"])

    legacy_hash = legacy_hash_directory(str(tmp_path), ["a"])

    assert legacy_hash == "226eccad8e66558c226e5c327d8270a2"
    assert legacy_hash != hash_directory(str(tmp_path), ["a"])


def test_copy_src_subset_supports_glob(tmp_path):
    """The documented ``src: src/*.h`` works for archives."""
    source, dest = tmp_path / "source", tmp_path / "dest"
    _fill(source, ["src/a.c", "src/b.h", "src/c.h", "other/d.h"])
    dest.mkdir()

    copy_src_subset(str(source), str(dest), "src/*.h", keep_licenses=False)

    assert sorted(file.name for file in dest.iterdir()) == ["b.h", "c.h"]


def test_copy_src_subset_glob_without_match(tmp_path):
    """A glob that matches nothing is reported to the user."""
    _fill(tmp_path / "source", ["src/a.c"])
    (tmp_path / "dest").mkdir()

    with pytest.raises(RuntimeError, match="not found"):
        copy_src_subset(
            str(tmp_path / "source"), str(tmp_path / "dest"), "*.h", keep_licenses=False
        )
