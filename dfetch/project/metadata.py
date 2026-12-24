"""Metadata."""

import datetime
import os
from urllib.parse import urlsplit, urlunsplit

import yaml
from typing_extensions import TypedDict

from dfetch.manifest.project import ProjectEntry
from dfetch.manifest.version import Version
from dfetch.util.util import always_str_list, str_if_possible


def _strip_userinfo(url: str) -> str:
    """Return *url* with any ``user:password@`` userinfo removed from the netloc.

    Credentials embedded in remote URLs would otherwise be persisted verbatim
    to ``.dfetch_data.yaml`` (mitigates DFT-13).
    """
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError:
        port = None
    host = parsed.hostname or ""
    if not host and not parsed.netloc:
        return url
    if ":" in host:
        # IPv6 literal: parsed.hostname strips the square brackets; restore them
        # so the reconstructed netloc remains a valid ``[host]:port`` form.
        host = f"[{host}]"
    netloc = f"{host}:{port}" if isinstance(port, int) else host
    return urlunsplit(
        (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
    )


DONT_EDIT_WARNING = """\
# This is a generated file by dfetch. Don't edit this, but edit the manifest.
# For more info see https://dfetch.rtfd.io/en/latest/getting_started.html
"""


class InvalidMetadataError(Exception):
    """Raised when a metadata file exists but cannot be parsed."""


class Dependency(TypedDict):
    """Argument types for dependency class construction."""

    branch: str
    tag: str
    revision: str
    remote_url: str
    destination: str
    source_type: str


class Options(TypedDict):  # pylint: disable=too-many-ancestors
    """Argument types for Metadata class construction."""

    last_fetch: datetime.datetime
    branch: str
    tag: str
    revision: str
    remote_url: str
    destination: str
    hash: str
    patch: str | list[str]
    dependencies: list["Dependency"]


class Metadata:
    """Metadata about a single versioned control system."""

    BASENAME = ".dfetch_data"
    EXT = "yaml"
    FILENAME = f"{BASENAME}.{EXT}"

    def __init__(self, kwargs: Options) -> None:
        """Create the metadata."""
        self._last_fetch: datetime.datetime = kwargs.get(
            "last_fetch",
            datetime.datetime(2000, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc),
        )

        self._version: Version = Version(
            branch=str(kwargs.get("branch", "")),
            tag=str(kwargs.get("tag", "")),
            revision=str(kwargs.get("revision", "")),
        )
        self._remote_url: str = str(kwargs.get("remote_url", ""))
        self._destination: str = str(kwargs.get("destination", ""))
        self._hash: str = str(kwargs.get("hash", ""))

        # Historically only a single patch was allowed
        self._patch: list[str] = always_str_list(kwargs.get("patch", []))

        self._dependencies: list[Dependency] = kwargs.get("dependencies", [])

    @classmethod
    def from_project_entry(cls, project: ProjectEntry) -> "Metadata":
        """Create a metadata object from a project entry."""
        data: Options = {
            "branch": project.branch,
            "tag": project.tag,
            "revision": project.revision,
            "remote_url": project.remote_url,
            "destination": project.destination,
            "last_fetch": datetime.datetime(
                2000, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc
            ),
            "hash": "",
            "patch": project.patch,
            "dependencies": [],
        }
        return cls(data)

    @classmethod
    def from_file(cls, path: str) -> "Metadata":
        """Load metadata file."""
        with open(path, encoding="utf-8") as metadata_file:
            try:
                data: Options = yaml.safe_load(metadata_file)["dfetch"]
            except yaml.YAMLError as exc:
                raise InvalidMetadataError(str(exc)) from exc
            except (KeyError, TypeError) as exc:
                raise InvalidMetadataError(str(exc)) from exc

            if not isinstance(data, dict):
                raise InvalidMetadataError(
                    f"Expected a mapping under 'dfetch', got {type(data).__name__}"
                )
            return cls(data)

    def fetched(
        self,
        version: Version,
        hash_: str = "",
        patch_: list[str] | None = None,
        dependencies: list[Dependency] | None = None,
    ) -> None:
        """Update metadata."""
        self._last_fetch = datetime.datetime.now(datetime.timezone.utc)
        self._version = version
        self._hash = hash_
        self._patch = patch_ or []
        self._dependencies = dependencies or []

    @property
    def version(self) -> Version:
        """Get the version."""
        return self._version

    @property
    def branch(self) -> str:
        """Branch as stored in the metadata."""
        return self._version.branch

    @property
    def tag(self) -> str:
        """Tag as stored in the metadata."""
        return self._version.tag

    @property
    def revision(self) -> str:
        """Revision as stored in the metadata."""
        return self._version.revision

    @property
    def remote_url(self) -> str:
        """Remote url as stored in the metadata."""
        return self._remote_url

    @property
    def last_fetch(self) -> datetime.datetime:
        """Last fetch as stored in the metadata."""
        return self._last_fetch

    def last_fetch_string(self) -> str:
        """Last fetch as stored in the metadata (converted to string)."""
        return self._last_fetch.strftime("%d/%m/%Y, %H:%M:%S")

    @property
    def hash(self) -> str:
        """Hash of directory as stored in the metadata.."""
        return self._hash

    @property
    def patch(self) -> list[str]:
        """The list of applied patches as stored in the metadata."""
        return self._patch

    @property
    def dependencies(self) -> list[Dependency]:
        """The list of dependency projects as stored in the metadata."""
        return self._dependencies

    @property
    def path(self) -> str:
        """Path to metadata file."""
        if os.path.isdir(self._destination):
            return os.path.realpath(os.path.join(self._destination, self.FILENAME))

        return os.path.realpath(self.single_file_path(self._destination))

    @classmethod
    def single_file_path(cls, destination: str) -> str:
        """Path to the metadata, next to *destination*, of a project that is one file."""
        filename = f"{cls.BASENAME}-{os.path.basename(destination)}.{cls.EXT}"
        return os.path.join(os.path.dirname(destination), filename)

    def __eq__(self, other: object) -> bool:
        """Check if other object is the same."""
        if not isinstance(other, Metadata):
            return NotImplemented
        return all(
            [
                other.remote_url == self.remote_url,
                other._version.tag == self._version.tag,
                other._version.branch == self._version.branch,
                other._version.revision == self._version.revision,
                other.hash == self.hash,
                other.patch == self.patch,
                other.dependencies == self.dependencies,
            ]
        )

    def dump(self) -> None:
        """Dump metadata file to correct path."""
        metadata: dict[str, dict[str, str | list[str] | list[Dependency]]] = {
            "dfetch": {
                "remote_url": _strip_userinfo(self.remote_url),
                "branch": self._version.branch,
                "revision": self._version.revision,
                "last_fetch": self.last_fetch_string(),
                "tag": self._version.tag,
                "hash": self.hash,
                "patch": str_if_possible(self.patch),
            }
        }

        if self.dependencies:
            metadata["dfetch"]["dependencies"] = [
                Dependency(
                    branch=dep["branch"],
                    tag=dep["tag"],
                    revision=dep["revision"],
                    remote_url=_strip_userinfo(dep["remote_url"]),
                    destination=dep["destination"],
                    source_type=dep["source_type"],
                )
                for dep in self.dependencies
            ]

        with open(self.path, "w+", encoding="utf-8") as metadata_file:
            metadata_file.write(DONT_EDIT_WARNING)
            yaml.dump(metadata, metadata_file)
