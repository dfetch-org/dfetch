"""Various patch utilities for VCS systems."""

from __future__ import annotations

import copy
import datetime
import difflib
import hashlib
import itertools
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.utils import format_datetime
from enum import Enum
from pathlib import Path
from typing import Any

import patch_ng

from dfetch.log import configure_external_logger, get_logger
from dfetch.util.util import check_no_path_traversal

configure_external_logger("patch_ng")
logger = get_logger(__name__)


class PatchType(Enum):
    """Type of patch."""

    DIFF = patch_ng.DIFF
    GIT = patch_ng.GIT
    HG = patch_ng.HG
    SVN = patch_ng.SVN
    PLAIN = patch_ng.PLAIN
    MIXED = patch_ng.MIXED


@dataclass
class PatchResult:
    """Result of applying a patch."""

    encoding_warning: bool = False


@dataclass(eq=False)
class Patch:
    """Patch object for parsing, manipulating, and applying patches.

    This class provides a high-level interface for working with patches, abstracting
    away the underlying patch_ng library. It supports loading patches from files or
    strings, applying them to a filesystem, and converting between different patch
    formats (e.g., git vs svn). It also allows for filtering out specific files and
    adding path prefixes to all files in the patch. The class is designed to be flexible
    and extensible, making it easier to work with patches in various contexts.
    """

    _patchset: patch_ng.PatchSet
    path: str = ""
    _result: PatchResult = field(default_factory=PatchResult)

    @staticmethod
    def from_file(path: str | Path) -> Patch:
        """Create patch object from file."""
        if not Path(path).is_file():
            raise RuntimeError(f'Patch file "{path}" not found')
        ps = patch_ng.fromfile(str(path))
        result = PatchResult()

        if not ps:
            with open(path, "rb") as patch_file:
                patch_text = patch_ng.decode_text(patch_file.read()).encode("utf-8")
                ps = patch_ng.fromstring(patch_text)

                if ps:
                    result.encoding_warning = True

        if not ps or not ps.items:
            raise RuntimeError(f'Invalid or empty patch: "{path}"')
        _join_renames(ps)
        return Patch(ps, path=str(path), _result=result)

    @staticmethod
    def from_bytes(data: bytes) -> Patch:
        """Create patch object from data bytes."""
        ps = patch_ng.fromstring(data)
        if not ps or not ps.items:
            raise RuntimeError("Invalid patch input")
        _join_renames(ps)
        return Patch(ps)

    @staticmethod
    def from_string(data: str) -> Patch:
        """Create patch object from str."""
        return Patch.from_bytes(data.encode("UTF-8", errors="surrogateescape"))

    @staticmethod
    def _unified_diff_new_file(path: Path, target: str) -> list[str]:
        """Create a unified diff for a new file, keeping its exact line endings."""
        with path.open(
            "r", encoding="utf-8", errors="surrogateescape", newline="\n"
        ) as new_file:
            lines = new_file.readlines()

        return list(
            difflib.unified_diff(
                [], lines, fromfile="/dev/null", tofile=target, lineterm="\n"
            )
        )

    @staticmethod
    def _for_new_file(file_path: str | Path, patch_type: PatchType) -> Patch:
        """Create a patch for a new untracked file, preserving file mode."""
        path = Path(file_path)
        # Git rejects patches if the paths are not the same as in the "diff --git" line
        target = f"b/{file_path}" if patch_type == PatchType.GIT else str(path)
        diff = Patch._unified_diff_new_file(path, target)

        if not diff:
            return Patch.empty().convert_type(patch_type)

        if patch_type == PatchType.GIT:
            return Patch.from_string(
                "".join(
                    [
                        f"diff --git a/{file_path} b/{file_path}\n",
                        f"new file mode {_git_mode(path)}\n",
                        f"index 0000000..{_git_blob_sha1(path)[:7]}\n",
                    ]
                    + diff
                )
            )

        if patch_type == PatchType.SVN:
            return Patch.from_string(
                "".join([f"Index: {file_path}\n", "=" * 67 + "\n"] + diff)
            )
        return Patch.from_string("".join(diff))

    @staticmethod
    def for_new_files(
        file_paths: list[str] | list[Path], patch_type: PatchType
    ) -> Patch:
        """Create a patch for multiple new files.

        Links are left out: following them could put content from outside the
        project in the patch.
        """
        patch: Patch | None = None
        for file in file_paths:
            if os.path.islink(file):
                logger.warning(
                    f"Left link {file} out of the patch, "
                    "its target could be outside of the project"
                )
                continue
            new_patch = Patch._for_new_file(file, patch_type)
            if not new_patch.is_empty():
                if patch is None:
                    patch = new_patch
                else:
                    patch.extend(new_patch)

        return patch if patch is not None else Patch.empty()

    @staticmethod
    def empty() -> Patch:
        """Create empty patch object."""
        return Patch(patch_ng.PatchSet())

    def is_empty(self) -> bool:
        """Check if the patch is empty."""
        return not self._patchset.items

    @property
    def files(self) -> list[str]:
        """Get a list of all target files."""
        return [patch.target.decode("utf-8") for patch in self._patchset.items]

    def apply(self, root: str = ".", fuzz: bool = True) -> PatchResult:
        """Apply this patch to a filesystem root."""
        self._create_non_utf8_files(root)
        for item in self._patchset.items:
            _keep_directory(item)

        if not self._patchset.apply(strip=0, root=root, fuzz=fuzz):
            raise RuntimeError(
                f'Applying patch "{self.path or "<inline patch>"}" failed'
            )

        return self._result

    def _create_non_utf8_files(self, root: str) -> None:
        """Create the files that patch_ng can't, it needs an UTF-8 name and content."""
        items = self._patchset.items
        self._patchset.items = [item for item in items if not _is_non_utf8(item)]
        for item in filter(_is_non_utf8, items):
            _create_file(item, root)

    def dump(self) -> str:
        """Serialize patch back to unified diff text."""
        if self.is_empty():
            return ""

        patch_lines: list[str] = []

        for p in self._patchset.items:
            for headline in p.header:
                patch_lines.append(_decode(headline.rstrip(b"\r\n")))

            patch_lines += _file_names(p)
            for h in p.hunks:
                patch_lines.append(
                    f"@@ -{h.startsrc},{h.linessrc} +{h.starttgt},{h.linestgt} @@"
                )
                for line in h.text:
                    patch_lines.append(_decode(line.removesuffix(b"\n")))
        return "\n".join(patch_lines) + "\n" if patch_lines else ""

    def dump_header(self, patch_info: PatchInfo) -> str:
        """Dump patch header based on patch type."""
        if self._patchset.type == PatchType.GIT.value:
            return patch_info.to_git_header()
        return ""

    def reverse(self) -> Patch:
        """Reverse this patch."""
        if self.is_empty():
            return self
        reversed_text = _reverse_patch(self.dump())
        if not reversed_text:
            raise RuntimeError("Failed to reverse patch")
        self._patchset = self.from_bytes(  # pylint: disable=protected-access
            reversed_text.encode("utf-8", errors="surrogateescape")
        )._patchset
        return self

    def filter(self, ignore: Sequence[str]) -> Patch:
        """Remove the ignored files."""
        filtered = patch_ng.PatchSet()
        filtered.type = self._patchset.type
        for p in self._patchset:
            if p.target.decode("utf-8") not in ignore:
                filtered.items.append(p)
        self._patchset = filtered
        return self

    def add_prefix(self, path_prefix: str) -> Patch:
        """Add path_prefix to all file paths."""
        prefix = path_prefix.strip("/").encode()
        if prefix:
            prefix += b"/"

        svn_index = re.compile(rb"^Index: (?P<target>.+)$")

        for file in self._patchset.items:
            file.source = _rewrite_path(prefix, file.source)
            file.target = _rewrite_path(prefix, file.target)

            for idx, line in enumerate(file.header):

                if line.startswith(b"diff --git "):
                    file.header[idx] = _git_header(file.source, file.target)[0]
                    break

                svn_match = svn_index.match(line)
                if svn_match:
                    file.header[idx] = b"Index: " + _rewrite_path(
                        prefix, svn_match.group("target")
                    )
                    break

        return self

    def convert_type(self, required: PatchType) -> Patch:
        """Convert patch type: patch_ng.GIT <-> patch_ng.SVN. No-op for other types."""
        if required.value == self._patchset.type:
            return self

        if required.value == patch_ng.GIT:
            for file in self._patchset.items:
                if file.type != required.value:
                    file.header = _git_header(file.source, file.target)
                    file.type = required.value
        elif required.value == patch_ng.SVN:
            for file in self._patchset.items:
                file.header = [b"Index: " + file.target + b"\n", b"=" * 67 + b"\n"]
                file.type = required.value
        else:
            # Unsupported conversion, leave headers and per-file types unchanged.
            return self
        self._patchset.type = required.value
        return self

    def extend(self, other: Patch | Sequence[Patch]) -> Patch:
        """Extend this patch with another patch or sequence of patches."""
        if isinstance(other, Patch):
            other = [other]

        for patch in other:
            if (
                patch._patchset.type  # pylint: disable=protected-access
                != self._patchset.type
            ):
                patch = copy.deepcopy(patch)
                patch.convert_type(PatchType(self._patchset.type))

            self._patchset.items += copy.copy(
                patch._patchset.items  # pylint: disable=protected-access
            )

        return self


def write_patch(path: Path, text: str) -> None:
    """Write a patch exactly as is, line endings are part of the patched content."""
    path.write_bytes(text.encode("utf-8", errors="surrogateescape"))


def _encode(text: str) -> bytes:
    """Opposite of :func:`_decode`."""
    return text.encode("utf-8", errors="surrogateescape")


def _decode(data: bytes) -> str:
    """Decode patch content, keeping bytes that aren't UTF-8 as surrogate escapes."""
    return data.decode("utf-8", errors="surrogateescape")


def _keep_directory(item: Any) -> None:
    """Add the prefixes that patch_ng strips from added, deleted and renamed files.

    They are already gone, without them files in a directory ``a`` or ``b`` would
    be mistaken for files in the root.
    """
    if b"/dev/null" in (item.source, item.target) or _is_rename(item):
        if item.source != b"/dev/null":
            item.source = b"a/%b" % item.source
        if item.target != b"/dev/null":
            item.target = b"b/%b" % item.target


def _is_rename(item: Any) -> bool:
    """Check if *item* only renames a file, any changes in it are in the next item."""
    return (
        item.type == patch_ng.GIT
        and not item.hunks
        and item.source != item.target
        and b"/dev/null" not in (item.source, item.target)
    )


def _file_names(item: Any) -> list[str]:
    """Create the lines with the old and new name of the file in *item*."""
    source, target = _decode(item.source), _decode(item.target)
    if _is_rename(item):
        return [f"rename from {source}", f"rename to {target}"]
    if item.type == patch_ng.GIT:
        source = source if source == "/dev/null" else f"a/{source}"
        target = target if target == "/dev/null" else f"b/{target}"
    return [f"--- {source}", f"+++ {target}"]


def _join_renames(patchset: patch_ng.PatchSet) -> None:
    """Fix what patch_ng makes of renamed files.

    It doesn't recognize renames if there is a space in the name. If the file is
    also changed, it doesn't see that those changes are in the git format as well.
    """
    for item, changes in zip(patchset.items, [*patchset.items[1:], None]):
        if _is_rename(item):
            item.mode = "rename"
            _restore_rename_paths(item)
            if changes and _has_same_paths(changes, item):
                changes.source, changes.target = item.source, item.target
                changes.type = patch_ng.GIT
    if all(item.type == patch_ng.GIT for item in patchset.items):
        patchset.type = patch_ng.GIT


def _restore_rename_paths(item: Any) -> None:
    """Undo that patch_ng strips a prefix, the names of a rename don't have one."""
    for source, target in itertools.product(
        (item.source, b"a/%b" % item.source), (item.target, b"b/%b" % item.target)
    ):
        if _git_header(source, target)[0] in item.header:
            item.source, item.target = source, target


def _has_same_paths(changes: Any, rename: Any) -> bool:
    """Check if *changes*, of which the names can have a prefix, belong to *rename*."""
    source, target = (
        re.sub(b"^[ab]/", b"", name) for name in (changes.source, changes.target)
    )
    return (source, target) == (rename.source, rename.target)


def _is_non_utf8(item: patch_ng.Patch) -> bool:
    """Check if *item* adds a file with a name or content that is not valid UTF-8."""
    if item.source != b"/dev/null":
        return False
    try:
        b"".join([item.target or b"", *item.hunks[0].text]).decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _create_file(item: patch_ng.Patch, root: str) -> None:
    """Create the file that is added by *item*, with exactly the bytes in the patch."""
    path = Path(root, os.fsdecode(item.target or b""))
    check_no_path_traversal(path, root)
    content = b"".join(line[1:] for line in item.hunks[0].text)
    if path.exists() and not (path.is_file() and path.read_bytes() == content):
        raise RuntimeError(f'Patch adds "{path}", but that already exists')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    mode = item.filemode or 0
    if stat.S_ISREG(mode):
        path.chmod(stat.S_IMODE(mode) & 0o777)


def _git_header(source: bytes, target: bytes) -> list[bytes]:
    """Create the git header for a file, ``/dev/null`` marks an added/deleted file."""
    if source == b"/dev/null":
        paths, extra = (target, target), [b"new file mode 100644\n"]
    elif target == b"/dev/null":
        paths, extra = (source, source), [b"deleted file mode 100644\n"]
    else:
        paths, extra = (source, target), []
    return [b"diff --git a/%b b/%b\n" % paths, *extra]


def _git_mode(path: Path) -> str:
    if path.is_symlink():
        return "120000"
    perms = stat.S_IMODE(path.stat().st_mode)
    return "100755" if perms & stat.S_IXUSR else "100644"


def _git_blob_sha1(path: Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    store = header + data
    return hashlib.sha1(store, usedforsecurity=False).hexdigest()


def _reverse_lines(lines: Sequence[bytes]) -> list[bytes]:
    """Swap the additions and deletions in the lines of a hunk."""
    reversed_lines: list[bytes] = []
    additions: list[bytes] = []
    deletions: list[bytes] = []

    for line in lines:
        line = line.removesuffix(b"\n")
        if line.startswith(b"+"):
            additions.append(b"-" + line[1:])
        elif line.startswith(b"-"):
            deletions.append(b"+" + line[1:])
        else:
            # flush accumulated lines before normal line
            reversed_lines += additions + deletions + [line]
            additions.clear()
            deletions.clear()

    return reversed_lines + additions + deletions


def _reverse_patch(patch_text: str) -> str:
    """Reverse the given patch."""
    patch = patch_ng.fromstring(patch_text.encode("utf-8", errors="surrogateescape"))

    reverse_patch_lines: list[bytes] = []

    if not patch:
        return ""

    _join_renames(patch)
    for file in patch.items:
        reverse_patch_lines.extend(line.rstrip(b"\r\n") for line in file.header)
        if _is_rename(file):
            reverse_patch_lines.append(b"rename from " + file.target)
            reverse_patch_lines.append(b"rename to " + file.source)
            continue
        reverse_patch_lines.append(b"--- " + file.target)
        reverse_patch_lines.append(b"+++ " + file.source)
        for hunk in file.hunks:
            # Rebuild hunk header
            reverse_patch_lines.append(
                f"@@ -{hunk.starttgt},{hunk.linestgt} +{hunk.startsrc},{hunk.linessrc} @@".encode()
            )
            reverse_patch_lines.extend(_reverse_lines(hunk.text))
        reverse_patch_lines.append(b"")  # blank line between files

    return _decode(b"\n".join(reverse_patch_lines))


@dataclass
class PatchAuthor:
    """Information about a patch author."""

    name: str
    email: str


@dataclass
class PatchInfo:
    """Information about a patch file."""

    author: PatchAuthor
    subject: str
    total_patches: int = 1
    current_patch_idx: int = 1
    revision: str = ""
    date: datetime.datetime = field(
        default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc)
    )
    description: str = ""

    def to_git_header(self) -> str:
        """Convert patch info to a string."""
        subject_line = (
            f"[PATCH {self.current_patch_idx}/{self.total_patches}] {self.subject}"
            if self.total_patches > 1
            else f"[PATCH] {self.subject}"
        )
        return (
            f"From {self.revision or '0000000000000000000000000000000000000000'} Mon Sep 17 00:00:00 2001\n"
            f"From: {self.author.name} <{self.author.email}>\n"
            f"Date: {format_datetime(self.date)}\n"
            f"Subject: {subject_line}\n"
            "\n"
            f"{self.description if self.description else self.subject}\n"
            "\n"
        )


def _rewrite_path(prefix: bytes, path: bytes) -> bytes:
    """Add prefix if a real path."""
    if path == b"/dev/null":
        return b"/dev/null"
    return prefix + path
