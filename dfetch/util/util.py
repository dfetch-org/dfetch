"""Generic python utilities."""

import fnmatch
import glob
import hashlib
import os
import shutil
import stat
import tempfile
from _hashlib import HASH
from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePath
from typing import Any

from dfetch.util.license import is_license_file


def _copy_entry(src_entry: str, dest_entry: str, root: str) -> None:
    """Copy a single file or directory *src_entry* to *dest_entry*.

    Raises :exc:`RuntimeError` if *src_entry* resolves outside *root*.
    """
    check_no_path_traversal(src_entry, root)
    if os.path.isdir(src_entry):
        shutil.copytree(src_entry, dest_entry, symlinks=True)
    else:
        shutil.copy2(src_entry, dest_entry)


def copy_directory_contents(src_dir: str, dest_dir: str) -> None:
    """Copy every entry in *src_dir* directly into *dest_dir*.

    Directories are copied recursively; files are copied with metadata.
    """
    for entry_name in os.listdir(src_dir):
        src_path = os.path.join(src_dir, entry_name)
        _copy_entry(
            src_path,
            os.path.join(dest_dir, entry_name),
            src_dir,
        )


def _copy_license_files_from(src_root: str, dest_dir: str) -> None:
    """Copy any license files found directly in *src_root* into *dest_dir*."""
    for entry_name in os.listdir(src_root):
        full_path = os.path.join(src_root, entry_name)
        check_no_path_traversal(full_path, src_root)
        if os.path.isfile(full_path) and is_license_file(entry_name):
            shutil.copy2(full_path, os.path.join(dest_dir, entry_name))


def _copy_glob_matches(src_root: str, dest_dir: str, pattern: str) -> None:
    """Copy whatever *pattern* matches inside *src_root* flat into *dest_dir*.

    A matched directory contributes its contents, matched files are copied as
    is. When matches are spread over several directories only the first one is
    used, just like for git projects.

    Raises:
        RuntimeError: When nothing matches *pattern*.
    """
    matches = sorted(glob.glob(os.path.join(glob.escape(src_root), pattern)))
    if not matches:
        raise RuntimeError(f"src {pattern!r} was not found in the extracted archive")

    chosen = unique_parent_dirs(matches)[0]
    if chosen in matches:
        check_no_path_traversal(chosen, src_root)
        copy_directory_contents(chosen, dest_dir)
        return
    for match in matches:
        if os.path.dirname(match) == chosen:
            _copy_entry(
                match, os.path.join(dest_dir, os.path.basename(match)), src_root
            )


def copy_src_subset(
    src_root: str, dest_dir: str, src: str, keep_licenses: bool
) -> None:
    """Copy a *src* sub-path from *src_root* into *dest_dir*.

    When *src* is a directory, its contents are copied flat into *dest_dir*.
    When *src* is a single file, that file is copied into *dest_dir*.
    When *src* is a glob pattern, see :func:`_copy_glob_matches`.
    If *keep_licenses* is ``True``, any license files found directly in
    *src_root* are also copied regardless of the *src* filter.

    Raises:
        RuntimeError: When *src* does not exist inside *src_root*.
    """
    src_path = os.path.join(src_root, src)
    check_no_path_traversal(src_path, src_root)
    resolved_src_path = os.path.realpath(src_path)
    if "*" in src and not os.path.lexists(src_path):
        _copy_glob_matches(src_root, dest_dir, src)
    elif os.path.isdir(resolved_src_path):
        copy_directory_contents(resolved_src_path, dest_dir)
    elif os.path.isfile(resolved_src_path):
        shutil.copy2(
            resolved_src_path,
            os.path.join(dest_dir, os.path.basename(resolved_src_path)),
        )
    else:
        raise RuntimeError(f"src {src!r} was not found in the extracted archive")

    if keep_licenses:
        _copy_license_files_from(src_root, dest_dir)


def _is_removable(path: Path) -> bool:
    """Return True when *path* exists and is not a protected license file."""
    return os.path.lexists(str(path)) and not (
        path.is_file() and is_license_file(path.name)
    )


def prune_files_by_pattern(directory: str, patterns: Sequence[str]) -> None:
    """Remove files and directories in *directory* matching *patterns*.

    License files are never removed even when they match a pattern.
    """
    # dict.fromkeys deduplicates while preserving first-seen order.
    # Sort longest path first so children are removed before their parents.
    paths = sorted(
        dict.fromkeys(find_matching_files(directory, patterns)),
        key=lambda p: len(str(p)),
        reverse=True,
    )
    for file_or_dir in paths:
        if _is_removable(file_or_dir):
            safe_rm(file_or_dir, within=directory)


def _remove_readonly(
    func: Any, path: str, exc_info: tuple[type[BaseException], BaseException, Any]
) -> None:
    if not os.access(path, os.W_OK):
        os.chmod(path, stat.S_IWUSR)
        func(path)
    else:
        raise exc_info[1].with_traceback(exc_info[2])


def find_non_matching_files(directory: str, patterns: Sequence[str]) -> Iterator[str]:
    """Find files NOT matching the given patterns."""
    for root, _, files in os.walk(directory):
        for basename in files:
            if not any(fnmatch.fnmatch(basename, pattern) for pattern in patterns):
                yield os.path.join(root, basename)


def find_matching_files(directory: str, patterns: Sequence[str]) -> Iterator[Path]:
    """Find files matching the given pattern."""
    directory_path = Path(directory)

    for pattern in patterns:
        pattern = pattern.removeprefix("/")
        matching_paths = directory_path.rglob(pattern)

        for path in matching_paths:
            yield Path(path)


def _safe_rm_single(path: str | Path, base: Path) -> None:
    """Remove a single *path*, verifying it resolves within *base*."""
    if not os.path.lexists(path):
        return
    if os.path.islink(path):
        check_no_path_traversal(Path(path).parent, base)
        os.unlink(path)
    else:
        check_no_path_traversal(path, base)
        if os.path.isdir(path):
            _safe_rmtree(str(path))
        else:
            os.remove(path)


def safe_rm(
    paths: str | Path | Sequence[str | Path],
    within: str | Path = ".",
) -> None:
    """Delete a file, directory or list of files/directories safely."""
    base = Path(within).resolve()
    paths_to_remove = (
        [paths] if isinstance(paths, str) or not isinstance(paths, Sequence) else paths
    )
    for path in paths_to_remove:
        _safe_rm_single(path, base)


def _safe_rmtree(path: str) -> None:
    """Delete an entire directory and all its subfolders and files."""
    try:
        shutil.rmtree(  # pylint: disable=deprecated-argument
            path, onerror=_remove_readonly
        )
    except PermissionError as exc:
        raise RuntimeError(
            f"File or directory in use, cannot remove files at {path}, remove manually and retry"
        ) from exc


@contextmanager
def in_directory(path: str | Path) -> Generator[str, None, None]:
    """Work temporarily in a given directory."""
    pwd = os.getcwd()
    if not os.path.isdir(path):
        path = os.path.dirname(path) or "."
    os.chdir(path)
    try:
        yield str(path)
    finally:
        os.chdir(pwd)


@contextmanager
def prefix_runtime_exceptions(
    prefix: str,
) -> Generator[None, None, None]:
    """Prefix any runtime error with given string."""
    try:
        yield None
    except RuntimeError as exc:
        raise RuntimeError(f"{prefix}: {exc}") from exc


def find_file(name: str, path: str = ".") -> list[str]:
    """Find all files with a specific name recursively in a directory."""
    return [
        os.path.join(root, name) for root, _, files in os.walk(path) if name in files
    ]


def _is_skipped(rel_path: PurePath, skiplist: set[str]) -> bool:
    """Return True when *rel_path* or one of its parent directories is in *skiplist*."""
    return any(
        candidate.as_posix() in skiplist for candidate in (rel_path, *rel_path.parents)
    )


def _files_to_hash(path: str, skiplist: list[str] | None) -> list[PurePath]:
    """List the files below *path* relative to it, in a reproducible order."""
    skip = {PurePath(entry).as_posix() for entry in skiplist or []}
    rel_paths = (
        PurePath(os.path.relpath(os.path.join(root, name), path))
        for root, _, files in os.walk(path)
        for name in files
    )
    return sorted(
        (rel_path for rel_path in rel_paths if not _is_skipped(rel_path, skip)),
        key=lambda rel_path: rel_path.as_posix(),
    )


def hash_directory(path: str, skiplist: list[str] | None) -> str:
    """Hash a directory with all its files, or a single file.

    The result only depends on the names and contents of the files, not on the
    order in which the file system happens to list them.

    Args:
        path: Directory (or single file) to hash.
        skiplist: Files and directories to leave out, relative to *path*.
    """
    digest = hashlib.md5(usedforsecurity=False)

    if os.path.isfile(path):
        name = os.path.basename(path)
        digest.update(hashlib.md5(os.fsencode(name), usedforsecurity=False).digest())
        return hash_file(path, digest).hexdigest()

    for rel_path in _files_to_hash(path, skiplist):
        # Hash the path and add to the digest to account for empty files/directories
        digest.update(
            hashlib.md5(os.fsencode(rel_path.name), usedforsecurity=False).digest()
        )
        digest = hash_file(os.path.join(path, rel_path), digest)

    return digest.hexdigest()


def legacy_hash_directory(path: str, skiplist: list[str] | None) -> str:
    """Hash a directory the way *Dfetch* 0.14 and older did.

    Only meant to recognise hashes in existing metadata files, so projects that
    were fetched with an older version are not reported as locally changed.
    """
    digest = hashlib.md5(usedforsecurity=False)
    skiplist = skiplist or []

    for root, _, files in os.walk(path):
        for name in files:
            if name not in skiplist:
                file_path = os.path.join(root, name)

                # Hash the path and add to the digest to account for empty files/directories
                digest.update(
                    hashlib.md5(os.fsencode(name), usedforsecurity=False).digest()
                )
                digest = hash_file(file_path, digest)

    return digest.hexdigest()


def hash_file(file_path: str, digest: HASH) -> HASH:
    """Hash the file at path."""
    if os.path.isfile(file_path):
        with open(file_path, "rb") as f_obj:
            buf = f_obj.read(1024 * 1024)
            while buf:
                digest.update(buf)
                buf = f_obj.read(1024 * 1024)

    return digest


def always_str_list(data: str | list[str]) -> list[str]:
    """Convert a string or list of strings into a list of strings.

    Args:
        data: A string or list of strings.

    Returns:
        A list of strings. Empty strings are converted to empty lists.
    """
    return data if not isinstance(data, str) else [data] if data else []


def str_if_possible(data: list[str]) -> str | list[str]:
    """Convert a single-element list to a string, otherwise keep as list.

    Args:
        data: A list of strings.

    Returns:
        A single string if the list has exactly one element, an empty string
        if the list is empty, otherwise the original list.
    """
    return "" if not data else data[0] if len(data) == 1 else data


def check_no_path_traversal(path: str | Path, root: str | Path) -> None:
    """Raise *RuntimeError* if *path* escapes *root*.

    Both *path* and *root* are resolved with :func:`os.path.realpath` before
    comparison, so symlinks and relative ``..`` components cannot bypass the
    check.

    See https://owasp.org/www-community/attacks/Path_Traversal

    Raises:
        RuntimeError: When *path* resolves to a location outside *root*.
    """
    resolved_root = os.path.realpath(root)
    resolved_path = os.path.realpath(path)
    try:
        escapes = os.path.commonpath([resolved_root, resolved_path]) != resolved_root
    except ValueError:
        # commonpath raises ValueError on Windows when paths span different drives
        escapes = True
    if escapes:
        raise RuntimeError(f"{str(path)!r} is outside root {str(root)!r}")


def strip_glob_prefix(path: str, pattern: str) -> str:
    """Return *path* with its leading glob-pattern prefix stripped.

    When the first ``len(pattern.parts)`` components of *path* match *pattern*
    (using :func:`fnmatch.fnmatch`), those components are removed and the
    remainder is returned.  If *path* does not match, or *path* has no
    components beyond the matched prefix, *path* is returned unchanged.

    This is useful after a glob-matched directory has been "promoted" to the
    root: it computes where a nested entry ends up relative to the new root.

    Args:
        path:    The original path whose prefix should be stripped.
        pattern: A glob pattern (may contain ``*`` wildcards) whose matched
                 portion forms the prefix to remove.

    Returns:
        The path with the matched prefix stripped, or *path* unchanged when no
        match is found.

    Examples::

        >>> strip_glob_prefix("some_dir_a/ext/lib", "some_dir_*")
        'ext/lib'
        >>> strip_glob_prefix("SomeFolder/SomeSubFolder/file.c", "SomeFolder/Some*")
        'file.c'
        >>> strip_glob_prefix("pkg/sub/module", "pkg")
        'sub/module'
        >>> strip_glob_prefix("unrelated/path", "pkg")
        'unrelated/path'
    """
    src_parts = PurePath(pattern).parts
    sub_parts = PurePath(path).parts
    depth = len(src_parts)

    if len(sub_parts) <= depth:
        return path

    candidate = str(PurePath(*sub_parts[:depth]))
    if fnmatch.fnmatch(candidate, pattern):
        return str(Path(*sub_parts[depth:]))

    return path


def resolve_absolute_path(path: str | Path) -> Path:
    """Return a guaranteed absolute Path, resolving symlinks.

    Args:
        path: A string or Path to resolve.

    Notes:
        - Uses os.path.realpath for reliable absolute paths across platforms.
        - Handles Windows drive-relative paths and expands '~'.
    """
    return Path(os.path.realpath(Path(path).expanduser()))


@contextmanager
def temp_file(suffix: str = "") -> Generator[str, None, None]:
    """Create a temporary file, yield its path, and always delete it on exit."""
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        yield tmp_path
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def glob_within_root(pattern: str, root: Path) -> tuple[list[str], list[str]]:
    """Expand *pattern* and split results by whether they resolve within *root*.

    Returns:
        A ``(safe, escaped)`` tuple where *safe* contains sorted paths that
        resolve inside *root* and *escaped* contains those that do not.
    """
    root_resolved = root.resolve()
    safe: list[str] = []
    escaped: list[str] = []
    for p in sorted(glob.glob(pattern)):
        (safe if Path(p).resolve().is_relative_to(root_resolved) else escaped).append(p)
    return safe, escaped


def _dir_for_path(path: str) -> str | None:
    """Return the directory represented by *path*.

    Returns *path* itself if it is a directory, its parent if it is a file
    (provided the parent is non-empty), or ``None`` for root-level files.
    """
    if os.path.isdir(path):
        return path
    parent = os.path.dirname(path)
    return parent or None


def unique_parent_dirs(paths: list[str]) -> list[str]:
    """Return the unique parent directories for a list of paths, preserving order.

    For each path that is a directory, the path itself is used.  For a file,
    its parent directory is used.  Root-level files (no parent) are skipped.
    Duplicates are removed while preserving the first-seen order.
    """
    dirs = (_dir_for_path(p) for p in paths)
    return list(dict.fromkeys(d for d in dirs if d is not None))


def move_directory_contents(src_dir: str, dest_dir: str) -> None:
    """Move every entry in *src_dir* directly into *dest_dir*.

    Complements :func:`copy_directory_contents`.
    """
    for entry in os.listdir(src_dir):
        shutil.move(os.path.join(src_dir, entry), dest_dir)
