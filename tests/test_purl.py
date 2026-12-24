"""Test the PURL creation."""

import pytest

from dfetch.util.purl import vcs_url_to_purl
from dfetch.vcs.archive import archive_url_to_purl


@pytest.mark.parametrize(
    "url,expected",
    [
        # GitHub
        ("https://github.com/dfetch-org/dfetch", "pkg:github/dfetch-org/dfetch"),
        ("git+https://github.com/dfetch-org/dfetch", "pkg:github/dfetch-org/dfetch"),
        ("https://github.com/dfetch-org/dfetch.git", "pkg:github/dfetch-org/dfetch"),
        ("git@github.com:dfetch-org/dfetch.git", "pkg:github/dfetch-org/dfetch"),
        ("ssh://github.com/dfetch-org/dfetch.git", "pkg:github/dfetch-org/dfetch"),
        ("ssh://git@github.com/dfetch-org/dfetch.git", "pkg:github/dfetch-org/dfetch"),
        (
            "ssh://git@github.com:22/dfetch-org/dfetch.git",
            "pkg:github/dfetch-org/dfetch",
        ),
        ("git+ssh://github.com/dfetch-org/dfetch.git", "pkg:github/dfetch-org/dfetch"),
        # Bitbucket
        ("https://bitbucket.org/team/repo.git", "pkg:bitbucket/team/repo"),
        ("https://bitbucket.org/team/repo", "pkg:bitbucket/team/repo"),
        ("git@bitbucket.org:team/repo.git", "pkg:bitbucket/team/repo"),
        ("ssh://git@bitbucket.org/team/repo.git", "pkg:bitbucket/team/repo"),
        ("ssh://git@bitbucket.org:22/team/repo.git", "pkg:bitbucket/team/repo"),
        # SVN
        (
            "svn://svn.example.com/team/repo",
            "pkg:generic/example/team/repo?vcs_url=svn://svn.example.com/team/repo",
        ),
        (
            "svn://svn.example.co.uk/team/repo",
            "pkg:generic/example/team/repo?vcs_url=svn://svn.example.co.uk/team/repo",
        ),
        (
            "svn+ssh://svn.example.com/team/repo",
            "pkg:generic/example/team/repo?vcs_url=svn%2Bssh://svn.example.com/team/repo",
        ),
        # GitLab
        (
            "https://gitlab.com/group/project.git",
            "pkg:generic/group/project?vcs_url=https://gitlab.com/group/project.git",
        ),
        (
            "https://gitlab.com/group/project",
            "pkg:generic/group/project?vcs_url=https://gitlab.com/group/project",
        ),
        (
            "git@gitlab.com:group/project.git",
            "pkg:generic/group/project?vcs_url=ssh://git%40gitlab.com/group/project.git",
        ),
        (
            "git+ssh://gitlab.com/group/project.git",
            "pkg:generic/group/project?vcs_url=git%2Bssh://gitlab.com/group/project.git",
        ),
        # Gitea
        (
            "https://gitea.example.com/org/repo.git",
            "pkg:generic/example/org/repo?vcs_url=https://gitea.example.com/org/repo.git",
        ),
        (
            "https://gitea.example.com/org/repo",
            "pkg:generic/example/org/repo?vcs_url=https://gitea.example.com/org/repo",
        ),
        # General VCS
        (
            "https://vcs.example.com/org/repo.git",
            "pkg:generic/example/org/repo?vcs_url=https://vcs.example.com/org/repo.git",
        ),
        (
            "git@vcs.example.com:org/repo.git",
            "pkg:generic/example/org/repo?vcs_url=ssh://git%40vcs.example.com/org/repo.git",
        ),
        (
            "https://unknown.org/namespace/name.git",
            "pkg:generic/unknown/namespace/name?vcs_url=https://unknown.org/namespace/name.git",
        ),
        (
            "git@unknown.org:namespace/name.git",
            "pkg:generic/unknown/namespace/name?vcs_url=ssh://git%40unknown.org/namespace/name.git",
        ),
        (
            "ssh://git@git.mycompany.eu/org/repo",
            "pkg:generic/mycompany/org/repo?vcs_url=ssh://git%40git.mycompany.eu/org/repo",
        ),
        (
            "ssh://git@git.mycompany.eu/mycompany/group/repo",
            "pkg:generic/mycompany/mycompany/group/repo?vcs_url=ssh://git%40git.mycompany.eu/mycompany/group/repo",
        ),
        (
            "svn://svn.mycompany.local/org/repo",
            "pkg:generic/mycompany/org/repo?vcs_url=svn://svn.mycompany.local/org/repo",
        ),
        (
            "svn://svn.mycompany.local/svn/org/repo",
            "pkg:generic/mycompany/org/repo?vcs_url=svn://svn.mycompany.local/svn/org/repo",
        ),
        (
            "svn://svn.code.sf.net/p/tortoisesvn/code",
            "pkg:generic/tortoisesvn/code?vcs_url=svn://svn.code.sf.net/p/tortoisesvn/code",
        ),
        (
            "https://vcs.example.com/org/repo",
            "pkg:generic/example/org/repo?vcs_url=https://vcs.example.com/org/repo",
        ),
        (
            "https://vcs.example.co.uk/org/repo",
            "pkg:generic/example/org/repo?vcs_url=https://vcs.example.co.uk/org/repo",
        ),
        (
            "git://git.git.savannah.gnu.org/automake.git",
            "pkg:generic/automake?vcs_url=git://git.git.savannah.gnu.org/automake.git",
        ),
        # A ".git" substring inside the path must not be stripped (only the suffix)
        (
            "https://gitlab.com/group/foo.github/project.git",
            "pkg:generic/group/foo.github/project?vcs_url=https://gitlab.com/group/foo.github/project.git",
        ),
        # Trailing slash – issue #1137
        ("https://github.com/cpputest/cpputest/", "pkg:github/cpputest/cpputest"),
        ("https://github.com/dfetch-org/dfetch/", "pkg:github/dfetch-org/dfetch"),
        ("https://bitbucket.org/team/repo/", "pkg:bitbucket/team/repo"),
        (
            "https://gitlab.com/group/project/",
            "pkg:generic/group/project?vcs_url=https://gitlab.com/group/project",
        ),
        (
            "https://vcs.example.com/org/repo/",
            "pkg:generic/example/org/repo?vcs_url=https://vcs.example.com/org/repo",
        ),
    ],
)
def test_remote_url_to_purl(url, expected):
    purl = vcs_url_to_purl(url)
    if expected is None:
        assert purl is None
    else:
        assert str(purl) == expected


# ---------------------------------------------------------------------------
# Archive URL → PURL (attribute-based to avoid percent-encoding sensitivity)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected_name,expected_namespace,expected_download_url",
    [
        (
            "https://example.com/releases/mylib-1.0.tar.gz",
            "mylib-1.0",
            "example.com",
            "https://example.com/releases/mylib-1.0.tar.gz",
        ),
        (
            "https://example.com/lib.zip",
            "lib",
            "example.com",
            "https://example.com/lib.zip",
        ),
        (
            "https://releases.example.com/project-2.1.tar.bz2",
            "project-2.1",
            "releases.example.com",
            "https://releases.example.com/project-2.1.tar.bz2",
        ),
        (
            "https://example.com/lib.tgz",
            "lib",
            "example.com",
            "https://example.com/lib.tgz",
        ),
        (
            "https://example.com/lib.tar.xz",
            "lib",
            "example.com",
            "https://example.com/lib.tar.xz",
        ),
        (
            "file:///tmp/local-archive.tar.gz",
            "local-archive",
            "",  # no hostname for file:// URLs
            "file:///tmp/local-archive.tar.gz",
        ),
    ],
)
def test_archive_url_to_purl_attributes(
    url, expected_name, expected_namespace, expected_download_url
):
    purl = archive_url_to_purl(url)
    assert purl.type == "generic"
    assert purl.name == expected_name
    assert (purl.namespace or "") == expected_namespace
    assert purl.qualifiers.get("download_url") == expected_download_url
    assert "vcs_url" not in (purl.qualifiers or {})


def test_archive_purl_with_version():
    url = "https://example.com/lib-1.0.tar.gz"
    purl = archive_url_to_purl(url, version="sha256:" + "a" * 64)
    assert purl.version == "sha256:" + "a" * 64


@pytest.mark.parametrize("tag", ["nightly", "1.2.3-rc1"])
def test_github_release_purl_keeps_complete_version(tag):
    """Different releases should not end up with the same purl."""
    url = f"https://github.com/org/repo/releases/download/{tag}/repo-{tag}.tar.gz"

    assert archive_url_to_purl(url).version == tag
