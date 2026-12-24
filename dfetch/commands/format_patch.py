"""Formatting patches.

*Dfetch* allows you to keep local changes to external projects in the form of
patch files. These patch files should be created with the `dfetch diff` command.
However, these patch files are relative to the :ref:`source directory <Source>`
of the project inside the superproject. This makes it hard to apply these patches
upstream, as upstream projects usually expect patches to be relative to their
root directory. The ``format-patch`` command reformats all patches of a project
to make them usable for the upstream project.

.. code-block:: console

   $ dfetch format-patch some-project

.. tabs::

    .. tab:: Git

        .. scenario-include:: ../features/format-patch-in-git.feature

    .. tab:: SVN

        .. scenario-include:: ../features/format-patch-in-svn.feature

"""

import argparse
import os
import pathlib

import dfetch.commands.command
import dfetch.manifest.project
import dfetch.project
from dfetch.log import get_logger
from dfetch.manifest.manifest import Manifest
from dfetch.project import create_super_project
from dfetch.project.gitsubproject import GitSubProject
from dfetch.project.subproject import SubProject
from dfetch.project.svnsubproject import SvnSubProject
from dfetch.util.util import (
    check_no_path_traversal,
    in_directory,
)
from dfetch.vcs.patch import Patch, PatchAuthor, PatchInfo, PatchType, write_patch

logger = get_logger(__name__)


class FormatPatch(dfetch.commands.command.Command):
    """Format a patch to upstream any changes.

    The ``format-patch`` command reformats all patches of
    the given subprojects to make the patches usable for the
    upstream project. The patches are converted to the upstream
    vcs system if required and they are made absolute again.
    """

    @staticmethod
    def create_menu(subparsers: dfetch.commands.command.SubparserActionType) -> None:
        """Add the menu for the format-patch action."""
        parser = dfetch.commands.command.Command.parser(subparsers, FormatPatch)
        parser.add_argument(
            "projects",
            metavar="<project>",
            type=str,
            nargs="*",
            help="Specific project(s) to format patches of",
        )
        parser.add_argument(
            "-o",
            "--output-directory",
            metavar="<output_directory>",
            type=str,
            default=None,
            help=(
                "Directory to write formatted patches to "
                "(default: current working directory). "
                "The output file is named after the patch. Without this option it is "
                "prefixed with 'formatted-' if it would replace an original patch."
            ),
        )

    def __call__(self, args: argparse.Namespace) -> None:
        """Perform the format patch."""
        superproject = create_super_project()

        had_errors: bool = False

        output_dir_path = pathlib.Path(args.output_directory or ".").resolve()

        check_no_path_traversal(output_dir_path, superproject.root_directory)

        output_dir_path.mkdir(parents=True, exist_ok=True)

        with in_directory(superproject.root_directory):
            # The original patches are still needed for the next update, only replace
            # them if their directory was explicitly chosen as output directory.
            reserved: set[pathlib.Path] | None = None
            if args.output_directory is None:
                reserved = _all_patches(superproject.manifest)

            for project in superproject.manifest.selected_projects(args.projects):
                try:
                    subproject = dfetch.project.create_sub_project(project)

                    # Check if the project has a patch, maybe suggest creating one?
                    if not subproject.patch:
                        logger.print_warning_line(
                            project.name,
                            f'skipped - there is no patch file, use "dfetch diff {project.name}"'
                            " to generate one instead",
                        )
                        continue

                    version = subproject.on_disk_version()
                    for idx, patch_file in enumerate(subproject.patch, start=1):

                        patch_info = PatchInfo(
                            author=PatchAuthor(
                                name=superproject.get_username(),
                                email=superproject.get_useremail(),
                            ),
                            subject=f"Patch for {project.name}",
                            total_patches=len(subproject.patch),
                            current_patch_idx=idx,
                            revision="" if not version else version.revision,
                        )

                        patch = Patch.from_file(patch_file).convert_type(
                            _determine_target_patch_type(subproject)
                        )
                        patch.add_prefix(_upstream_prefix(subproject))

                        output_patch_file = _output_path(
                            output_dir_path, patch_file, reserved
                        )
                        check_no_path_traversal(
                            output_patch_file, superproject.root_directory
                        )
                        write_patch(
                            output_patch_file,
                            patch.dump_header(patch_info) + patch.dump(),
                        )

                        logger.print_info_line(
                            project.name,
                            f"formatted patch written to {output_patch_file.relative_to(os.getcwd())}",
                        )
                except RuntimeError as exc:
                    logger.print_error_line(project.name, str(exc))
                    had_errors = True

        if had_errors:
            raise RuntimeError()


def _all_patches(manifest: Manifest) -> set[pathlib.Path]:
    """List the patches of all projects in the *manifest*."""
    return {
        pathlib.Path(patch).resolve()
        for project in manifest.projects
        for patch in project.patch
    }


def _output_path(
    output_dir: pathlib.Path, patch_file: str, reserved: set[pathlib.Path] | None
) -> pathlib.Path:
    """Determine where to write the formatted patch.

    If there are *reserved* paths, none of these is chosen and the chosen one is added.
    """
    output = output_dir / pathlib.Path(patch_file).name
    if reserved is None:
        return output
    while output.resolve() in reserved:
        output = output.with_name(f"formatted-{output.name}")
    reserved.add(output.resolve())
    return output


def _upstream_prefix(subproject: SubProject) -> str:
    """Determine the directory upstream that the patch paths are relative to."""
    source = subproject.source.rstrip("/")
    if "*" in source:
        return source.split("*", maxsplit=1)[0].rstrip("/")

    # The directory of a single file isn't part of the patch, but its name is.
    file = pathlib.PurePosixPath(source)
    destination = pathlib.Path(subproject.local_path)
    if destination.is_file() or (file.suffix and (destination / file.name).is_file()):
        return "" if file.parent == file.parent.parent else str(file.parent)
    return source


def _determine_target_patch_type(subproject: SubProject) -> PatchType:
    """Determine the subproject type for the patch."""
    if isinstance(subproject, GitSubProject):
        required_type = PatchType.GIT
    elif isinstance(subproject, SvnSubProject):
        required_type = PatchType.SVN
    else:
        required_type = PatchType.PLAIN

    return required_type
