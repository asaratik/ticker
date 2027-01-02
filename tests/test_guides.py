"""Keep the split guides reachable as tests and user workflows evolve."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_local_guide_links_and_scenario_references():
    index = ROOT / "README.md"
    checklist = ROOT / "docs/validation.md"
    assert "(docs/validation.md)" in index.read_text(encoding="utf-8")
    visited = set()
    pending = [index]
    while pending:
        page = pending.pop()
        if page in visited:
            continue
        visited.add(page)
        text = page.read_text(encoding="utf-8")
        for href in re.findall(r"\]\(([^)]+)\)", text):
            if "://" in href:
                continue
            path, _, anchor = href.partition("#")
            target = (page.parent / path).resolve() if path else page
            assert target.exists(), (page, href)
            if anchor:
                headings = re.findall(r"^#+ (.*)$", target.read_text(encoding="utf-8"), re.M)
                assert anchor in {re.sub(r"[^\w\s-]", "", h.lower()).replace(" ", "-")
                                  for h in headings}, (page, href)
            if target.suffix == ".md" and target.parent in (ROOT / "docs", ROOT / "connectiq"):
                pending.append(target)

    assert checklist in visited
    scenarios = re.findall(r"^(?:- \[[ xX]\] \*\*|\| )([A-Z]\d+) ",
                           checklist.read_text(encoding="utf-8"), re.M)
    assert scenarios
    assert len(scenarios) == len(set(scenarios)), "Use a unique ID for each trial in the run log"
