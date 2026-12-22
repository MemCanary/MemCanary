"""Every link, image and anchor in the README that points into this repository leads somewhere.

PyPI shows the README too, so its links into the repository must be absolute.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
PROSE = re.sub(r"```.*?```", "", README, flags=re.S)
HERE = re.compile(
    r"https://(?:github\.com/MemCanary/MemCanary/(?:blob|tree)|"
    r"raw\.githubusercontent\.com/MemCanary/MemCanary)/main/"
)
TARGETS = sorted(
    {
        HERE.sub("", target)
        for groups in re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", PROSE)
        for target in groups
        if target and (HERE.match(target) or not target.startswith("https://"))
    }
)


def test_links_were_found() -> None:
    assert {"assets/logo.svg", "assets/logo-dark.svg", "docs/taxonomy.md"} <= set(TARGETS)


def test_links_work_on_pypi() -> None:
    links = re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", PROSE)
    targets = [target for groups in links for target in groups if target]
    assert [t for t in targets if not t.startswith(("https://", "#"))] == []


@pytest.mark.parametrize("target", TARGETS)
def test_target_exists(target: str) -> None:
    path, _, anchor = target.partition("#")
    if path:
        assert (ROOT / path).exists()
    else:
        titles = re.findall(r"^#+ (.+)$", PROSE, re.M)
        slugs = {re.sub(r"[^\w -]", "", title).lower().replace(" ", "-") for title in titles}
        assert anchor in slugs
