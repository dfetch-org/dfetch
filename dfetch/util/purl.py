"""Module to convert VCS remote URLs to valid Package URLs (PURLs).

Supports: GitHub, Bitbucket, SVN, SSH paths, and generic VCS URLs.
"""

import re
from urllib.parse import urlparse, urlsplit, urlunsplit

from packageurl import PackageURL
from tldextract import TLDExtract

# Although tldextract can fetch the latest suffix list, we don't want that here
NO_FETCH_EXTRACT = TLDExtract(suffix_list_urls=(), extra_suffixes=("local",))

# Matches SSH-style Git URLs like:
#   git@gitlab.com:org/repo.git
#   git+ssh://git@github.com/org/repo
#   ssh://git@git.mycompany.eu/org/repo
#
SSH_REGEX = re.compile(
    r"^(?:git@|git\+ssh://git@|ssh://)(?P<host>[^/:]+)[:/](?P<path>.+?)(?:\.git)?$",
    re.IGNORECASE,
)

GITHUB_REGEX = re.compile(
    r".*github\.com(?::\d+)?[:/](?P<org>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$",
    re.IGNORECASE,
)

BITBUCKET_REGEX = re.compile(
    r".*bitbucket\.org(?::\d+)?[:/](?P<org>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$",
    re.IGNORECASE,
)

# These domains have no specific Purl type, but adding the domain to the purl doesn't add any value
EXCLUDED_DOMAINS = ["gitlab", "gitea", "gitee", "sf", "gnu"]

# Name given to a package or group if it is not extractable from the URL
DEFAULT_NAME = "unknown"


def _namespace_and_name_from_domain_and_path(domain: str, path: str) -> tuple[str, str]:
    """Split the full path to a name and namespace."""
    domain = NO_FETCH_EXTRACT(domain).domain
    parts: list[str] = [domain] if domain not in EXCLUDED_DOMAINS else []

    if path:
        parts.extend(path.split("/"))
    name = parts[-1] if parts and parts[-1] else DEFAULT_NAME
    namespace = "/".join(parts[:-1])

    return namespace, name


def _known_purl_types(
    remote_url: str, version: str | None = None, subpath: str | None = None
) -> PackageURL | None:
    match = GITHUB_REGEX.match(remote_url)
    if match:
        return PackageURL(
            type="github",
            namespace=match.group("org"),
            name=match.group("repo"),
            version=version,
            subpath=subpath,
        )

    match = BITBUCKET_REGEX.match(remote_url)
    if match:
        return PackageURL(
            type="bitbucket",
            namespace=match.group("org"),
            name=match.group("repo"),
            version=version,
            subpath=subpath,
        )
    return None


def _vcs_namespace_and_name(remote_url: str) -> tuple[str, str, str]:
    """Derive namespace, name, and normalised URL for a generic VCS remote URL.

    Returns:
        A ``(namespace, name, remote_url)`` tuple where *remote_url* may have
        been normalised (e.g. SSH short-form converted to ``ssh://`` scheme).
    """
    parsed = urlparse(remote_url)
    path = parsed.path.lstrip("/")
    if "svn" in parsed.scheme or "svn." in parsed.netloc:
        namespace, name = _namespace_and_name_from_domain_and_path(parsed.netloc, path)
        namespace = namespace.removeprefix("p/")
        namespace = namespace.replace("/svn/", "/")
    else:
        match = SSH_REGEX.match(remote_url)
        if match:
            namespace, name = _namespace_and_name_from_domain_and_path(
                match.group("host"), match.group("path")
            )
            if not parsed.scheme:
                remote_url = f"ssh://{parsed.path.replace(':', '/')}"
        else:
            namespace, name = _namespace_and_name_from_domain_and_path(
                remote_url, path.removesuffix(".git")
            )
    return namespace, name, remote_url


def vcs_url_to_purl(
    vcs_url: str, version: str | None = None, subpath: str | None = None
) -> PackageURL:
    """Convert a VCS remote URL to a valid PackageURL object.

    Supports GitHub, Bitbucket, SVN, SSH paths, and generic VCS URLs.
    Optionally specify version and subpath.
    """
    vcs_url = vcs_url.rstrip("/")
    purl = _known_purl_types(vcs_url, version, subpath)
    if purl:
        return purl
    namespace, name, vcs_url = _vcs_namespace_and_name(vcs_url)
    return PackageURL(
        type="generic",
        namespace=namespace,
        name=name,
        version=version,
        qualifiers={"vcs_url": vcs_url},
        subpath=subpath,
    )


def strip_userinfo(url: str) -> str:
    """Return *url* with any ``user:password@`` userinfo removed from the netloc.

    Credentials embedded in remote URLs would otherwise be persisted verbatim
    to ``.dfetch_data.yaml`` (mitigates DFT-13) or shown in the output.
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
