"""Unit tests for SvnRepo.export() argument safety."""

import os
from unittest.mock import patch

import pytest

from dfetch.vcs.svn import SvnRemote, SvnRepo, _match_auto_props_eol_style
from tests.workspace import requires_svn, sh, svn_repo


def test_export_with_revision_passes_correct_args():
    """export() must produce the exact expected SVN command."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        SvnRepo.export("svn://example.com/repo", rev="12345", dst="/tmp/out")
        mock_run.assert_called_once()
        assert mock_run.call_args[0][1] == [
            "svn",
            "--non-interactive",
            "export",
            "--force",
            "--revision",
            "12345",
            "svn://example.com/repo",
            "/tmp/out",
        ]


def test_export_without_revision_omits_revision_args():
    """export() with no revision must produce the exact expected SVN command."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        SvnRepo.export("svn://example.com/repo", dst="/tmp/out")
        mock_run.assert_called_once()
        assert mock_run.call_args[0][1] == [
            "svn",
            "--non-interactive",
            "export",
            "--force",
            "svn://example.com/repo",
            "/tmp/out",
        ]


def test_export_with_native_eol_passes_correct_args():
    """export() with a native eol must pass --native-eol to svn."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        SvnRepo.export("svn://example.com/repo", dst="/tmp/out", native_eol="LF")
        mock_run.assert_called_once()
        assert mock_run.call_args[0][1] == [
            "svn",
            "--non-interactive",
            "export",
            "--force",
            "--native-eol",
            "LF",
            "svn://example.com/repo",
            "/tmp/out",
        ]


def test_export_rejects_invalid_native_eol():
    """Only LF and CRLF are valid native eol values; never invoke svn otherwise."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        with pytest.raises(ValueError):
            SvnRepo.export("svn://example.com/repo", native_eol="--something")
        mock_run.assert_not_called()


@pytest.mark.parametrize(
    "name, props, filename, expected",
    [
        ("global rule", "* = svn:eol-style=LF", "any.txt", "LF"),
        ("propget path prefix", ". - * = svn:eol-style=CRLF", "any.txt", "CRLF"),
        ("extension match", "*.bat = svn:eol-style=CRLF", "run.bat", "CRLF"),
        ("extension mismatch", "*.bat = svn:eol-style=CRLF", "run.sh", None),
        (
            "last match wins",
            "* = svn:eol-style=LF\n*.bat = svn:eol-style=CRLF",
            "run.bat",
            "CRLF",
        ),
        (
            "multiple props per pattern",
            "* = svn:keywords=Id;svn:eol-style=LF",
            "a.c",
            "LF",
        ),
        ("no eol-style prop", "* = svn:keywords=Id", "a.c", None),
        ("empty props", "", "a.c", None),
    ],
)
def test_match_auto_props_eol_style(name, props, filename, expected):
    """Auto-props patterns must resolve to the correct svn:eol-style."""
    assert _match_auto_props_eol_style(props, filename) == expected, name


def test_eol_style_for_maps_to_lowercase(tmp_path):
    """eol_style_for must translate svn:eol-style to 'lf'/'crlf'."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        mock_run.return_value.stdout = b". - * = svn:eol-style=LF"
        assert SvnRepo(tmp_path).eol_style_for("ext/mylib/_") == "lf"


def test_eol_style_for_native_gives_no_preference(tmp_path):
    """svn:eol-style=native means platform default, not a dfetch preference."""
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        mock_run.return_value.stdout = b". - * = svn:eol-style=native"
        assert SvnRepo(tmp_path).eol_style_for("ext/mylib/_") is None


def test_eol_style_for_without_svn_returns_none(tmp_path):
    """A missing svn binary must not break the update."""
    with patch(
        "dfetch.vcs.svn.run_on_cmdline",
        side_effect=RuntimeError("svn not available on system, please install"),
    ):
        assert SvnRepo(tmp_path).eol_style_for("ext/mylib/_") is None


def test_export_tolerates_non_utf8_output():
    """Regression test for #1383: export() must not crash on non-UTF-8 svn stdout.

    Real-world SVN servers (e.g. accessed over HTTP on Windows) can emit
    output in the system code page (such as CP1252) rather than UTF-8, for
    example when printing exported file paths containing accented
    characters. ``_run_svn`` used to hardcode ``.decode()`` (UTF-8), so a
    byte sequence that is invalid UTF-8 but valid CP1252 (like 0xe9, "e"
    with an acute accent) crashed the whole update instead of the export
    completing.
    """
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        mock_run.return_value.stdout = b"A    r\xe9sum\xe9.txt\n"
        SvnRepo.export("svn://example.com/repo", dst="/tmp/out")


def test_run_svn_tolerates_non_utf8_output():
    """Regression test for #1383 at the lower level: any _run_svn caller must not crash.

    ``_run_svn`` is used by several ``SvnRepo`` methods (info, externals,
    files_in_path, ...). Non-UTF-8 bytes in svn's stdout must be decoded
    with a fallback (CP1252) instead of raising, and CP1252-decodable
    bytes must round-trip to the original text.
    """
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        mock_run.return_value.stdout = "Path: café\n".encode("cp1252")
        assert SvnRepo.files_in_path("svn://example.com/repo/café") == ["Path: café"]


def test_export_rejects_non_digit_revision():
    """Space-containing or flag-like revision strings must raise ValueError.

    Before the fix, passing rev='--revision 12345' would be split on spaces and
    inject '--revision' and '12345' as separate SVN arguments, allowing option
    injection by any caller that bypasses the digit-only validation in
    svnsubproject.py.  The subprocess must never be invoked for an invalid rev.
    """
    with patch("dfetch.vcs.svn.run_on_cmdline") as mock_run:
        with pytest.raises(ValueError):
            SvnRepo.export("svn://example.com/repo", rev="--revision 12345")
        mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# Regressions
# ---------------------------------------------------------------------------


def test_externals_with_multiple_revisions():
    """The dash in ``-r <rev>`` isn't mistaken for the ``<path> -`` separator."""
    output = os.linesep.join(
        ["ext - -r 2 ^/tags/v1/b one", "-r 3 ^/trunk/b two", "-r4 ^/trunk/c three"]
    )

    externals = SvnRepo._parse_externals(output, "file:///repo", "/top")

    assert [(ext.path, ext.revision) for ext in externals] == [
        ("ext/one", "2"),
        ("ext/two", "3"),
        ("ext/three", "4"),
    ]


@requires_svn
def test_browse_tag(tmp_path):
    """``trunk`` and ``branches`` don't have a directory with the name of the tag."""
    url = svn_repo(tmp_path / "repo", {"a": "1"})
    sh("svn", "copy", "-m", "Tag", f"{url}/trunk", f"{url}/tags/v1")

    with SvnRemote(url).browse_tree("v1") as ls:
        assert ls("") == [("a", False)]


@pytest.fixture(name="svn_config")
def _svn_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    name = "Subversion" if os.name == "nt" else ".subversion"
    (tmp_path / name).mkdir()
    return tmp_path / name / "config"


@pytest.mark.parametrize(
    "config, expected",
    [
        ("", True),
        ("[miscellany]\n# global-ignores = x\n", True),
        ("[miscellany]\nglobal-ignores =\n", False),
        ("[miscellany]\nglobal-ignores = *.x\n  *.o\n", True),
        ("[miscellany]\nglobal-ignores = %(a)s\na = %(b)s\nb = *.o\n", True),
        ("[miscellany]\nglobal-ignores = %(a)s\n[DEFAULT]\na = *.o\n", True),
        ("[miscellany]\nglobal-ignores = %(unknown)s 100% *.o\n", True),
        ("[miscellany]\nglobal-ignores = %(a)s *.x %(a)s\na = *.o\n", True),
        ("[miscellany]\nglobal-ignores = %(global-ignores)s *.o\n", False),
        ("[miscellany]\nglobal-ignores = *.o %(a)s\na = %(b)s\nb = %(a)s\n", False),
        ("[miscellany]\nglobal-ignores = *.o\n[Miscellany]\nglobal-ignores =\n", False),
        (
            (
                "[miscellany]\nglobal-ignores = *.o\n[Miscellany]\nglobal-ignores = *.o\n"
                "[miscellany]\nglobal-ignores =\n"
            ),
            False,
        ),
        ("[DEFAULT]\nglobal-ignores = *.c\n", True),
        ("[DEFAULT]\nglobal-ignores = *.c\n[miscellany]\n", True),
        ("[DEFAULT]\nglobal-ignores = *.c\n[miscellany]\na = b\n", False),
        ("this is no valid configuration", True),
    ],
)
def test_default_ignores_can_be_configured(svn_config, config, expected):
    """The configuration of the user replaces the defaults of svn."""
    svn_config.write_text(config)

    with patch.object(SvnRepo, "_inherited_property", return_value=""):
        assert ("*.o" in SvnRepo._global_ignores("lib")) == expected


@requires_svn
def test_inherited_ignores_are_read_exactly(tmp_path, monkeypatch):
    """Each line of the property is a pattern, on any level above the directory."""
    working_copy = tmp_path / "wc"
    sh("svn", "checkout", svn_repo(tmp_path / "remote", {"lib/a": "1"}), working_copy)
    monkeypatch.chdir(working_copy)
    for directory, patterns in ((".", "a - b\ncache data\n"), ("trunk/lib", "*.gen")):
        sh("svn", "propset", "svn:global-ignores", patterns, directory)

    ignores = SvnRepo._global_ignores("trunk/lib")

    assert sorted(ignores[-3:]) == ["*.gen", "a - b", "cache data"]
