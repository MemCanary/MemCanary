"""Every relative link, image and anchor in the README leads somewhere."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
PROSE = re.sub(r"```.*?```", "", README, flags=re.S)
TARGETS = sorted(
    {
        target
        for groups in re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", PROSE)
        for target in groups
        if target and not target.startswith("https://")
    }
)


def test_links_were_found() -> None:
    assert {"assets/logo.svg", "assets/logo-dark.svg", "docs/taxonomy.md"} <= set(TARGETS)


@pytest.mark.parametrize("target", TARGETS)
def test_target_exists(target: str) -> None:
    path, _, anchor = target.partition("#")
    if path:
        assert (ROOT / path).exists()
    else:
        titles = re.findall(r"^#+ (.+)$", PROSE, re.M)
        slugs = {re.sub(r"[^\w -]", "", title).lower().replace(" ", "-") for title in titles}
        assert anchor in slugs
