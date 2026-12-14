"""Check links in the phase-1 navigation inventory without network access."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS = (
    ROOT / "docs/features/README.md",
    ROOT / "docs/architecture/MONOREPO_TRANSITION_2297.md",
)
LINK = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")


def test_catalog_relative_links_resolve_inside_repository():
    missing = []
    for document in DOCUMENTS:
        for target in LINK.findall(document.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            path = (document.parent / target).resolve()
            if not path.is_relative_to(ROOT) or not path.exists():
                missing.append(f"{document.relative_to(ROOT)}: {target}")
    assert not missing, "Missing or out-of-repository links:\n" + "\n".join(missing)
