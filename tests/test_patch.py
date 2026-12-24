"""Test the patch module."""

# mypy: ignore-errors
# flake8: noqa

import difflib
import os
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dfetch.util.util import in_directory
from dfetch.vcs.patch import (
    Patch,
    PatchType,
    _reverse_patch,
)
from tests.workspace import git_commit, sh, write_files


def _normalize(patch: str) -> str:
    """Normalize patch text for stable comparisons."""
    return textwrap.dedent(patch).lstrip("\r\n").rstrip() + "\n"


def test_create_git_patch_for_new_file(tmp_path):
    """Check basic patch generation for new files."""
    test_file = Path("test.txt")

    with in_directory(tmp_path):
        test_file.write_text("Hello World\n\nLine above is empty\n")
        actual_patch = Patch._for_new_file(str(test_file), PatchType.GIT)

    expected_patch = "\n".join(
        [
            f"diff --git a/{test_file} b/{test_file}",
            "new file mode 100644",
            "index 0000000..8029fa5",
            "--- /dev/null",
            f"+++ b/{test_file}",
            "@@ -0,0 +1,3 @@",
            "+Hello World",
            "+",
            "+Line above is empty",
            "",
        ]
    )

    assert actual_patch.dump() == expected_patch


def test_create_svn_patch_for_new_file(tmp_path):
    """Check basic patch generation for new files."""
    test_file = Path("test.txt")

    with in_directory(tmp_path):
        test_file.write_text("Hello World\n\nLine above is empty\n")
        actual_patch = Patch._for_new_file(str(test_file), PatchType.SVN)

    expected_patch = "\n".join(
        [
            f"Index: {test_file}",
            "===================================================================",
            "--- /dev/null",
            f"+++ {test_file}",
            "@@ -0,0 +1,3 @@",
            "+Hello World",
            "+",
            "+Line above is empty",
            "",
        ]
    )

    assert actual_patch.dump() == expected_patch


def test_reverse_patch_simple_addition():
    """Test reversing a simple addition patch."""
    patch = _normalize("""
        Index: README.md
        ===================================================================
        --- README.md
        +++ README.md
        @@ -1,1 +1,2 @@
         Patched file for SomeProject
        +Update to patched file for SomeProject
    """)

    expected = _normalize("""
        Index: README.md
        ===================================================================
        --- README.md
        +++ README.md
        @@ -1,2 +1,1 @@
         Patched file for SomeProject
        -Update to patched file for SomeProject
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_replacement_order():
    """Test reversing a replacement patch."""
    patch = _normalize("""
        Index: README.md
        ===================================================================
        --- README.md
        +++ README.md
        @@ -1,2 +1,1 @@
        -Patched file for SomeProject
        -Update to patched file for SomeProject
        +Generated file for SomeProject
    """)

    expected = _normalize("""
        Index: README.md
        ===================================================================
        --- README.md
        +++ README.md
        @@ -1,1 +1,2 @@
        -Generated file for SomeProject
        +Patched file for SomeProject
        +Update to patched file for SomeProject
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_mixed_context():
    """Test reversing a patch with mixed additions and deletions."""
    patch = _normalize("""
        --- a/file.txt
        +++ b/file.txt
        @@ -1,4 +1,4 @@
         line one
        -line two
        +line TWO
         line three
         line four
    """)

    expected = _normalize("""
        --- b/file.txt
        +++ a/file.txt
        @@ -1,4 +1,4 @@
         line one
        -line TWO
        +line two
         line three
         line four
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_multiple_hunks():
    """Test reversing a patch with multiple hunks."""
    patch = _normalize("""
        --- a/file.txt
        +++ b/file.txt
        @@ -1,2 +1,2 @@
        -old line 1
        +new line 1
         unchanged
        @@ -5,2 +5,3 @@
         context
        +added line
         more context
    """)

    expected = _normalize("""
        --- b/file.txt
        +++ a/file.txt
        @@ -1,2 +1,2 @@
        -new line 1
        +old line 1
         unchanged
        @@ -5,3 +5,2 @@
         context
        -added line
         more context
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_file_creation():
    """Test reversing a file creation patch."""
    patch = _normalize("""
        --- /dev/null
        +++ b/newfile.txt
        @@ -0,0 +1,2 @@
        +hello
        +world
    """)

    expected = _normalize("""
        --- b/newfile.txt
        +++ /dev/null
        @@ -1,2 +0,0 @@
        -hello
        -world
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_file_deletion():
    """Test reversing a file deletion patch."""
    patch = _normalize("""
        --- a/oldfile.txt
        +++ /dev/null
        @@ -1,2 +0,0 @@
        -goodbye
        -cruel world
    """)

    expected = _normalize("""
        --- /dev/null
        +++ a/oldfile.txt
        @@ -0,0 +1,2 @@
        +goodbye
        +cruel world
    """)

    assert _reverse_patch(patch) == expected


def test_reverse_patch_zero_length_hunk():
    """Test reversing a patch with a zero-length hunk (insertion)."""
    patch = _normalize("""
        --- a/file.txt
        +++ b/file.txt
        @@ -3,0 +3,1 @@
        +inserted
    """)

    expected = _normalize("""
        --- b/file.txt
        +++ a/file.txt
        @@ -3,1 +3,0 @@
        -inserted
    """)

    assert _reverse_patch(patch) == expected


# Random small file: 5-15 lines, each line 5-20 chars (filtered to exclude control chars)
st_file_lines = st.lists(
    st.text(
        min_size=5,
        max_size=20,
        alphabet=st.characters(
            blacklist_categories=("Cc", "Cs", "Zl", "Zp"), blacklist_characters="\r\n"
        ),
    ),
    min_size=5,
    max_size=15,
)


@settings(max_examples=1000)
@given(original_lines=st_file_lines, rng=st.randoms())
def test_reverse_patch_small_random(original_lines, rng):
    """Test patch generation and reversal on small random files."""
    original = "\n".join(original_lines + [""])

    # Decide randomly: line shuffle OR char shuffle
    if rng.choice([True, False]):
        modified_lines = original_lines[:]
        rng.shuffle(modified_lines)
    else:
        modified_lines = []
        for line in original_lines:
            chars = list(line)
            rng.shuffle(chars)
            modified_lines.append("".join(chars))

    modified = "\n".join(modified_lines + [""])

    # Generate forward and reverse patches
    patch_forward = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            modified.splitlines(keepends=True),
            fromfile="file.txt",
            tofile="file.txt",
            lineterm="\n",
        )
    )

    patch_reverse = _reverse_patch(patch_forward)

    if not patch_forward:
        # No changes detected; skip
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        target_file = tmp_path / "file.txt"
        target_file.write_text(modified)
        patch_file = tmp_path / "reverse.patch"
        patch_file.write_text(patch_reverse)

        try:
            Patch.from_file(patch_file).apply(root=str(tmp_path))
        except Exception as e:
            pytest.fail(reason=f"Reverse patch failed: {e}")

        restored = target_file.read_text()
        assert restored == original, "Reverse patch did not restore original!"


def test_patch_prefix_new_file(tmp_path):
    """Test adding prefix to new file."""
    original_patch = "\n".join(
        [
            "diff --git a/test.txt b/test.txt",
            "new file mode 100644",
            "index 0000000..8029fa5",
            "--- /dev/null",
            "+++ b/test.txt",
            "@@ -0,0 +1,3 @@",
            "+Hello World",
            "+",
            "+Line above is empty",
            "",
        ]
    )

    original_patch_file = tmp_path / "original.patch"
    original_patch_file.write_text(original_patch)

    expected_patch = "\n".join(
        [
            "diff --git a/src/test.txt b/src/test.txt",
            "new file mode 100644",
            "index 0000000..8029fa5",
            "--- /dev/null",
            "+++ b/src/test.txt",
            "@@ -0,0 +1,3 @@",
            "+Hello World",
            "+",
            "+Line above is empty",
            "",
        ]
    )

    prefixed_patch = Patch.from_file(original_patch_file).add_prefix(
        path_prefix="src",
    )

    assert prefixed_patch.dump() == expected_patch


# ---------------------------------------------------------------------------
# Regressions
# ---------------------------------------------------------------------------


def test_patch_from_missing_file():
    """A patch in the manifest that doesn't exist is reported to the user."""
    with pytest.raises(RuntimeError, match="not found"):
        Patch.from_file("does-not-exist.patch")


@pytest.mark.parametrize("content", [b"new\n", b"crlf\r\nfile\r\n", b"\xe9t\xe9\n"])
def test_new_file_patch_is_accepted_by_git(tmp_path, monkeypatch, content):
    """Git recreates exactly the same file from the patch."""
    target = tmp_path / "target"
    git_commit(target, {"existing": "1"})
    write_files(tmp_path / "source", {"new.txt": content})
    monkeypatch.chdir(tmp_path / "source")

    new_file = Patch.for_new_files(["new.txt"], PatchType.GIT)
    (tmp_path / "x.patch").write_text(
        new_file.dump(), encoding="utf-8", errors="surrogateescape", newline=""
    )
    sh("git", "apply", "--whitespace=nowarn", tmp_path / "x.patch", cwd=target)

    assert (target / "new.txt").read_bytes() == content


@pytest.mark.skipif(os.name == "nt", reason="Windows has no executable bit")
def test_new_file_that_is_not_utf8_keeps_its_mode(tmp_path, monkeypatch):
    """A script is still executable after applying the patch."""
    write_files(tmp_path / "source", {"run.sh": b"# \xe9\n"})
    (tmp_path / "source" / "run.sh").chmod(0o755)
    (tmp_path / "target").mkdir()
    monkeypatch.chdir(tmp_path / "source")

    new_file = Patch.for_new_files(["run.sh"], PatchType.GIT)
    new_file.apply(root=str(tmp_path / "target"))

    assert os.access(tmp_path / "target" / "run.sh", os.X_OK)


@pytest.mark.skipif(sys.platform != "linux", reason="Needs any byte in file names")
def test_prefix_keeps_file_names_that_are_not_utf8(tmp_path, monkeypatch):
    """Git needs the same name in all headers of a file."""
    name = os.fsdecode(b"\xff.txt")
    write_files(tmp_path, {name: "1\n"})
    monkeypatch.chdir(tmp_path)

    patch = Patch.for_new_files([name], PatchType.GIT).add_prefix("src").dump()

    assert f"diff --git a/src/{name} b/src/{name}\n" in patch
    assert f"+++ b/src/{name}\n" in patch


def _patch_with_new_file(tmp_path, monkeypatch, name, content):
    write_files(tmp_path / "source", {name: content})
    (tmp_path / "target").mkdir()
    monkeypatch.chdir(tmp_path / "source")
    return Patch.for_new_files([name], PatchType.GIT)


@pytest.mark.skipif(sys.platform != "linux", reason="Needs any byte in file names")
def test_new_file_with_name_that_is_not_utf8_is_applied(tmp_path, monkeypatch):
    """The content can be UTF-8 while the name isn't."""
    name = os.fsdecode(b"\xff.txt")
    new_file = _patch_with_new_file(tmp_path, monkeypatch, name, "1\n")

    new_file.apply(root=str(tmp_path / "target"))

    assert (tmp_path / "target" / name).read_text() == "1\n"


def test_new_file_that_is_not_utf8_does_not_replace_another(tmp_path, monkeypatch):
    """Upstream can add a file with the same name in a newer version."""
    new_file = _patch_with_new_file(tmp_path, monkeypatch, "a.txt", b"\xe9\n")
    write_files(tmp_path / "target", {"a.txt": "upstream"})

    with pytest.raises(RuntimeError, match="already exists"):
        new_file.apply(root=str(tmp_path / "target"))

    assert (tmp_path / "target" / "a.txt").read_text() == "upstream"


def test_new_file_that_is_not_utf8_can_already_be_there(tmp_path, monkeypatch):
    """Nothing is lost if the content is the same."""
    new_file = _patch_with_new_file(tmp_path, monkeypatch, "a.txt", b"\xe9\n")
    write_files(tmp_path / "target", {"a.txt": b"\xe9\n"})

    new_file.apply(root=str(tmp_path / "target"))

    assert (tmp_path / "target" / "a.txt").read_bytes() == b"\xe9\n"


@pytest.mark.parametrize(
    "hunk", ["", "--- a/o n\n+++ b/n n\n@@ -1,1 +1,1 @@\n-1\n+2\n"]
)
def test_rename_can_be_reversed(tmp_path, hunk):
    """The file gets its old name and content back."""
    rename = "similarity index 90%\nrename from o n\nrename to n n\n"
    text = f"diff --git a/o n b/n n\n{rename}{hunk}"
    (tmp_path / "o n").write_text("1\n")

    Patch.from_string(text).apply(root=str(tmp_path))
    assert (tmp_path / "n n").read_text() == ("2\n" if hunk else "1\n")
    assert Patch.from_string(text).dump() == text

    Patch.from_string(text).reverse().apply(root=str(tmp_path))
    assert (tmp_path / "o n").read_text() == "1\n"
    assert not (tmp_path / "n n").exists()


@pytest.mark.parametrize("name", ["a/x", "b/x"])
@pytest.mark.parametrize("patch_type", ["diff --git a/{0} b/{0}\n", ""])
def test_files_in_directory_named_like_a_prefix(tmp_path, name, patch_type):
    """Files in ``a`` and ``b`` aren't mistaken for files in the root."""
    header = patch_type.format(name)
    source, target = (f"a/{name}", f"b/{name}") if header else (name, name)
    mode = "{} file mode 100644\n" if header else ""
    added = (
        f"{header}{mode.format('new')}--- /dev/null\n+++ {target}\n@@ -0,0 +1 @@\n+1\n"
    )
    deleted = f"{header}{mode.format('deleted')}--- {source}\n+++ /dev/null\n@@ -1 +0,0 @@\n-1\n"
    (tmp_path / "x").write_text("root\n")

    Patch.from_string(added).apply(root=str(tmp_path))
    assert (tmp_path / name).read_text() == "1\n"

    Patch.from_string(deleted).apply(root=str(tmp_path))
    assert not (tmp_path / name).exists()
    assert (tmp_path / "x").read_text() == "root\n"


def test_rename_in_directory_named_like_a_prefix(tmp_path):
    """The right file is renamed, there is no prefix in the names of a rename."""
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x").write_text("1\n")
    (tmp_path / "x").write_text("root\n")
    text = "diff --git a/a/x b/b/y\nsimilarity index 100%\nrename from a/x\nrename to b/y\n"

    assert Patch.from_string(text).dump() == text
    Patch.from_string(text).apply(root=str(tmp_path))

    assert (tmp_path / "b" / "y").read_text() == "1\n"
    assert (tmp_path / "x").read_text() == "root\n"

    Patch.from_string(text).reverse().apply(root=str(tmp_path))
    assert (tmp_path / "a" / "x").read_text() == "1\n"
