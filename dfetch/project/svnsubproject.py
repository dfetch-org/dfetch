"""SVN specific implementation."""

import os
import pathlib
import urllib.parse

from dfetch.log import get_logger
from dfetch.manifest.project import ProjectEntry
from dfetch.manifest.version import Version
from dfetch.project.metadata import Dependency
from dfetch.project.subproject import SubProject
from dfetch.util.license import is_license_file
from dfetch.util.purl import strip_userinfo
from dfetch.util.util import (
    find_matching_files,
    find_non_matching_files,
    safe_rm,
)
from dfetch.vcs.svn import SvnRemote, SvnRepo, get_svn_version

logger = get_logger(__name__)


class SvnSubProject(SubProject):
    """A svn subproject."""

    NAME = "svn"

    def __init__(self, project: ProjectEntry):
        """Create a Svn subproject."""
        super().__init__(project)
        self._remote_repo = SvnRemote(self.remote)

    @property
    def remote_repo(self) -> SvnRemote:
        """Return the underlying remote repository object."""
        return self._remote_repo

    def check(self) -> bool:
        """Check if is SVN."""
        return self._remote_repo.is_svn()

    @staticmethod
    def revision_is_enough() -> bool:
        """See if this VCS can uniquely distinguish branch with revision only."""
        return False

    def _latest_revision_on_branch(self, branch: str) -> str:
        """Get the latest revision on a branch."""
        if branch not in (SvnRepo.DEFAULT_BRANCH, "", " "):
            branch = f"branches/{branch}"
        return self._get_revision(branch)

    def _does_revision_exist(self, revision: str) -> bool:
        """Check if the given revision exists."""
        raise NotImplementedError(
            "In SVN only a revision is NOT enough, this should not be called!"
        )

    def _list_of_tags(self) -> list[str]:
        """Get list of all available tags."""
        return self._remote_repo.list_of_tags()

    @staticmethod
    def list_tool_info() -> None:
        """Print out version information."""
        try:
            tool, version = get_svn_version()
            SubProject._log_tool(tool, version)
        except RuntimeError as exc:
            logger.debug(
                f"Something went wrong trying to get the version of svn: {exc}"
            )
            SubProject._log_tool("svn", "<not found in PATH>")

    def _determine_what_to_fetch(self, version: Version) -> tuple[str, str, str]:
        """Based on the given version, determine what to fetch.

        Args:
            version (Version): Version that needs to be fetched

        Raises:
            RuntimeError: Invalid revision

        Returns:
            Tuple[str, str, str]: branch, branch_path, revision
        """
        if version.tag:
            branch_path = f"tags/{version.tag}/"
            branch = ""
        elif version.branch == " ":
            branch_path = ""
            branch = " "
        else:
            branch = version.branch or SvnRepo.DEFAULT_BRANCH
            branch_path = (
                f"branches/{branch}"
                if branch != SvnRepo.DEFAULT_BRANCH
                else SvnRepo.DEFAULT_BRANCH
            )

        branch_path = urllib.parse.quote(branch_path)

        revision = version.revision or self._get_revision(branch_path)

        if not revision.isdigit():
            raise RuntimeError(f"{revision} must be a number for SVN")

        return (branch, branch_path, revision)

    def _export_license(
        self, root_url: str, license_file: str, revision: str, native_eol: str
    ) -> None:
        """Export the license to the destination, or next to it if that is a file."""
        dest = self.local_path
        if not os.path.isdir(dest):
            dest = os.path.dirname(dest) or "."
            # A license in the root is most likely the one of the superproject itself
            if os.path.samefile(dest, ".") and os.path.lexists(license_file):
                logger.warning(
                    f"Kept the existing {license_file}, the one of {strip_userinfo(self.remote)} is not added"
                )
                return
        SvnRepo.export(f"{root_url}/{license_file}", revision, dest, native_eol)

    def _remove_ignored_files(self) -> None:
        """Remove any ignored files, whilst keeping license files."""
        for file_or_dir in find_matching_files(self.local_path, self.ignore):
            if not (file_or_dir.is_file() and is_license_file(file_or_dir.name)):
                safe_rm(file_or_dir)

    def _fetch_impl(
        self, version: Version, eol_hint: str | None = None
    ) -> tuple[Version, list[Dependency]]:
        """Get the revision of the remote and place it at the local path."""
        branch, branch_path, revision = self._determine_what_to_fetch(version)

        # Let svn itself produce the requested line endings; this applies to
        # files marked 'svn:eol-style=native', other files keep their bytes.
        native_eol = {"lf": "LF", "crlf": "CRLF"}.get(eol_hint or "", "")

        complete_path = "/".join(
            filter(None, [self.remote, branch_path.strip(), self.source])
        ).strip("/")

        # When exporting a file, the destination directory must already exist
        pathlib.Path(os.path.dirname(self.local_path)).mkdir(
            parents=True, exist_ok=True
        )

        complete_path, file_pattern = self._parse_file_pattern(complete_path)

        SvnRepo.export(complete_path, revision, self.local_path, native_eol)

        if file_pattern:
            for file in find_non_matching_files(self.local_path, (file_pattern,)):
                os.remove(file)
            if not os.listdir(self.local_path):
                logger.warning(
                    f"The 'src:' filter '{self.source}' didn't match any files "
                    f"from '{strip_userinfo(self.remote)}'"
                )

        if self.source:
            root_branch_path = f"{self.remote}/{branch_path}".strip("/")
            license_files = SvnSubProject._license_files(root_branch_path)
            if license_files:
                self._export_license(
                    root_branch_path, license_files[0], revision, native_eol
                )

        if self.ignore:
            self._remove_ignored_files()

        return (
            Version(tag=version.tag, branch=branch, revision=revision),
            self._fetch_externals(complete_path, revision),
        )

    def _fetch_externals(self, complete_path: str, revision: str) -> list[Dependency]:
        """Detect and log SVN externals that were exported with the project."""
        logger.update_status("Indexing externals")
        vcs_deps = []
        for external in SvnRepo.externals_from_url(complete_path, revision):
            path_display = "./" + external.path.lstrip("./")
            display_branch = external.branch or SvnRepo.DEFAULT_BRANCH
            self._log_project(
                f'Found & fetched external "{path_display}" '
                f"({external.url} @ {Version(tag=external.tag, branch=display_branch, revision=external.revision)})",
            )
            vcs_deps.append(
                Dependency(
                    remote_url=external.url,
                    destination=external.path,
                    branch=external.branch,
                    tag=external.tag,
                    revision=external.revision,
                    source_type="svn-external",
                )
            )
        return vcs_deps

    @staticmethod
    def _parse_file_pattern(complete_path: str) -> tuple[str, str]:
        if complete_path.count("*") > 1:
            raise RuntimeError("Only single * supported in 'src:'!")

        glob_filter = ""
        if complete_path.count("*") == 1:
            before, after = complete_path.split("*", maxsplit=1)
            complete_path, before_star = before.rsplit("/", maxsplit=1)
            glob_filter = f"{before_star}*{after}"
        return complete_path, glob_filter

    def _get_info(self, branch: str) -> dict[str, str]:
        return SvnRepo.get_info_from_target(f"{self.remote}/{branch}")

    @staticmethod
    def _license_files(url_path: str) -> list[str]:
        return [
            str(license)
            for license in filter(is_license_file, SvnRepo.files_in_path(url_path))
        ]

    def _get_revision(self, branch: str) -> str:
        return self._get_info(branch)["Revision"]

    def get_default_branch(self) -> str:
        """Get the default branch of this repository."""
        return SvnRepo.DEFAULT_BRANCH

    def list_of_branches(self) -> list[str]:
        """Return trunk plus any branches found under ``branches/``."""
        return [SvnRepo.DEFAULT_BRANCH, *self._remote_repo.list_of_branches()]
