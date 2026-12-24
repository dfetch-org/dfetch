"""Test the format-patch command."""

# mypy: ignore-errors
# flake8: noqa

import os
from pathlib import Path

import pytest

from tests.workspace import (
    dfetch,
    git_commit,
    git_superproject,
    list_files,
    project,
    sh,
    write_files,
    write_manifest,
)


def _patched(tmp_path, monkeypatch, src, changes, files=None):
    """Create a superproject with a patch for *changes* and return both repos."""
    remote = git_commit(tmp_path / "remote", files or {"src/a.c": "1\n"})
    main = git_superproject(tmp_path / "super", project("lib", remote, src=src))
    monkeypatch.chdir(main)
    write_files(main / "lib", changes)
    assert dfetch("diff", "lib")
    write_manifest(main, project("lib", remote, src=src, patch="lib.patch"))
    return remote, main


def test_original_patch_is_not_overwritten(tmp_path, monkeypatch):
    """The next update still needs the original patch."""
    _, main = _patched(tmp_path, monkeypatch, "src", {"a.c": "2\n"})
    before = (main / "lib.patch").read_text()

    assert dfetch("format-patch")

    assert (main / "lib.patch").read_text() == before
    assert "a/src/a.c" in (main / "formatted-lib.patch").read_text()


@pytest.mark.parametrize(
    "src, changes",
    [
        ("src", {"a.c": "2\n"}),
        ("src", {"new.c": "new\n"}),
        ("src", {"a.c": "2\n", "new.c": "new\n"}),
        ("src/a.c", {"a.c": "2\n"}),
    ],
    ids=["modified", "new file", "modified and new", "single file"],
)
def test_formatted_patch_applies_upstream(tmp_path, monkeypatch, src, changes):
    """Upstream can use the formatted patch as is."""
    remote, main = _patched(tmp_path, monkeypatch, src, changes)

    assert dfetch("format-patch", "--output-directory", "out")
    sh("git", "apply", main / "out" / "lib.patch", cwd=remote)

    for name, content in changes.items():
        assert (remote / "src" / name).read_text() == content


def test_crlf_patch_survives_update_and_format(tmp_path, monkeypatch):
    """Windows line endings are part of the content of a patch."""
    changed = {"a.c": b"2\r\n5\r\n"}
    files = {"src/a.c": b"1\r\n5\r\n"}
    remote, main = _patched(tmp_path, monkeypatch, "src", changed, files)

    assert dfetch("update", "--force")
    assert (main / "lib" / "a.c").read_bytes() == changed["a.c"]

    assert dfetch("format-patch", "--output-directory", "out")
    sh("git", "apply", main / "out" / "lib.patch", cwd=remote)
    assert (remote / "src" / "a.c").read_bytes() == changed["a.c"]


def test_explicit_output_directory_replaces_the_original(tmp_path, monkeypatch):
    """Naming the directory of the patch is a request to replace it."""
    _, main = _patched(tmp_path, monkeypatch, "src", {"a.c": "2\n"})

    assert dfetch("format-patch", "--output-directory", ".")

    assert "a/src/a.c" in (main / "lib.patch").read_text()
    assert not (main / "formatted-lib.patch").exists()


def test_other_patches_are_not_overwritten(tmp_path, monkeypatch):
    """The name of the formatted patch can already be in use by another patch."""
    remote, main = _patched(tmp_path, monkeypatch, "src", {"a.c": "2\n"})
    original = (main / "lib.patch").read_text()
    (main / "formatted-lib.patch").write_text(original)
    patches = "\n      - lib.patch\n      - formatted-lib.patch"
    write_manifest(main, project("lib", remote, src="src", patch=patches))

    assert dfetch("format-patch")

    assert (main / "lib.patch").read_text() == original
    assert (main / "formatted-lib.patch").read_text() == original
    assert len(list(main.glob("formatted-formatted-*lib.patch"))) == 2


def test_line_endings_are_not_translated(tmp_path, monkeypatch):
    """Text files on Windows get CRLF line endings, that would change the patch."""
    write_text = Path.write_text

    def windows_write_text(self, data, encoding=None, errors=None, newline=None):
        return write_text(self, data, encoding, errors, newline or "\r\n")

    monkeypatch.setattr(Path, "write_text", windows_write_text)

    files = {"src/a.c": b"1\r\n5\r\n"}
    _, main = _patched(tmp_path, monkeypatch, "src", {"a.c": b"2\r\n5\r\n"}, files)
    assert dfetch("format-patch", "--output-directory", "out")

    for patch in (main / "lib.patch", main / "out" / "lib.patch"):
        assert b"+2\r\n" in patch.read_bytes()
        assert b"\r\r\n" not in patch.read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="Symlinks need extra rights on Windows")
def test_format_patch_does_not_write_through_links(tmp_path, monkeypatch):
    """The name that is chosen can be a link to a file outside of the project."""
    _, main = _patched(tmp_path, monkeypatch, "src", {"a.c": "2\n"})
    write_files(tmp_path, {"outside": "keep"})
    (main / "formatted-lib.patch").symlink_to(tmp_path / "outside")

    assert not dfetch("format-patch")
    assert (tmp_path / "outside").read_text() == "keep"


@pytest.mark.parametrize("names", [("a.c", "z.c"), ("old name", "new name")])
@pytest.mark.parametrize("edited", [True, False])
@pytest.mark.parametrize("src", ["src", ""])
def test_renamed_file(tmp_path, monkeypatch, names, edited, src):
    """A rename is restored by an update and is accepted upstream."""
    content = "".join(f"{line}\n" for line in range(20))
    old, new = names
    remote = git_commit(tmp_path / "remote", {f"src/{old}": content, "src/b": "1\n"})
    entry = project("lib", remote, patch="lib.patch", **({"src": src} if src else {}))
    main = git_superproject(tmp_path / "super", entry)
    monkeypatch.chdir(main)
    lib = main / "lib" / ("" if src else "src")
    (lib / old).rename(lib / new)
    expected = content.replace("5\n", "five\n") if edited else content
    git_commit(main, {(lib / new).relative_to(main).as_posix(): expected, "x": "1"})

    assert dfetch("diff", "lib")
    assert dfetch("update", "--force")
    assert dfetch("format-patch", "lib", "-o", "out")
    sh("git", "apply", main / "out" / "lib.patch", cwd=remote)

    for directory in (lib, remote / "src"):
        assert sorted(list_files(directory)) == sorted(["b", new])
        assert (directory / new).read_text() == expected
