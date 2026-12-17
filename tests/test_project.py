"""Checks on the repository itself: version numbers agree, and the docs match the code."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_version_numbers_agree():
    from campi_version import __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    citation = (ROOT / "CITATION.cff").read_text()
    assert re.search(rf"^version: {re.escape(__version__)}$", citation, re.M), \
        "CITATION.cff 'version' must match campi_version.py"


def test_changes_has_this_version_or_unreleased_on_top():
    from campi_version import __version__
    heads = re.findall(r"^## (\S+)", (ROOT / "CHANGES.md").read_text(), re.M)
    assert heads[0] in ("Unreleased", f"v{__version__}"), heads[0]
    assert f"v{__version__}" in heads, f"CHANGES.md has no '## v{__version__}' section"
