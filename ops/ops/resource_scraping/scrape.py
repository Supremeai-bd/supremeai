#!/usr/bin/env python3
"""Unified awesome-list README scraper — SSOT for the three former scrape.py copies.

Replaces scripts/ops/resource_scraping/{awesome_go,awesome_python,awesome_selfhosted}/scrape.py,
which were byte-similar except for the source URL and output filename
(awesome_go additionally carried a second fallback URL — preserved here).

Usage:
    python3 scripts/ops/resource_scraping/scrape.py --source awesome_go
    python3 scripts/ops/resource_scraping/scrape.py            # all three, in order
"""

import argparse
import json
import re
import urllib.error
import urllib.request

SOURCES = {
    "awesome_go": {
        "label": "awesome-go",
        "urls": [
            "https://raw.githubusercontent.com/avelino/awesome-go/master/README.md",
            "https://raw.githubusercontent.com/awesome-go/awesome-go/master/README.md",
        ],
        "output": "awesome_go.json",
    },
    "awesome_python": {
        "label": "awesome-python",
        "urls": [
            "https://raw.githubusercontent.com/vinta/awesome-python/master/README.md",
        ],
        "output": "awesome_python.json",
    },
    "awesome_selfhosted": {
        "label": "awesome-selfhosted",
        "urls": [
            "https://raw.githubusercontent.com/awesome-selfhosted/awesome-selfhosted/master/README.md",
        ],
        "output": "awesome_selfhosted.json",
    },
}


def fetch_readme(urls):
    for url in urls:
        try:
            with urllib.request.urlopen(url) as response:  # nosec B310 - fixed-scheme https URLs from repo SSOT
                return response.read().decode("utf-8")
        except urllib.error.URLError as e:
            print(f"Failed to fetch README from {url}: {e}")
    return None


def parse_readme(content):
    lines = content.split("\n")
    categories = {}
    current_category = None

    for line in lines:
        # Check for category heading (## Category Name)
        if line.startswith("## "):
            current_category = line[3:].strip()
            categories[current_category] = []
        # Check for list item that looks like: - [name](url) - description
        elif current_category and line.strip().startswith("- ["):
            match = re.match(r"\s*-\s*\[([^\]]+)\]\(([^)]+)\)\s*-\s*(.+)", line.strip())
            if match:
                name, url, description = match.groups()
                categories[current_category].append({
                    "name": name.strip(),
                    "url": url.strip(),
                    "description": description.strip(),
                })
            else:
                # Try without description
                match = re.match(r"\s*-\s*\[([^\]]+)\]\(([^)]+)\)", line.strip())
                if match:
                    name, url = match.groups()
                    categories[current_category].append({
                        "name": name.strip(),
                        "url": url.strip(),
                        "description": "",
                    })

    # Remove empty categories
    return {k: v for k, v in categories.items() if v}


def scrape(source_key: str) -> None:
    src = SOURCES[source_key]
    print(f"Fetching {src['label']} README...")
    content = fetch_readme(src["urls"])
    if content is None:
        print(f"Skipping {source_key}: no README could be fetched.")
        return

    print("Parsing README...")
    data = parse_readme(content)

    with open(src["output"], "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Successfully scraped {len(data)} categories.")
    print(f"Data saved to {src['output']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scrape awesome-list READMEs into JSON category maps."
    )
    parser.add_argument(
        "--source",
        choices=sorted(SOURCES),
        action="append",
        dest="sources",
        help="which list to scrape (repeatable). Default: all three.",
    )
    args = parser.parse_args()
    for key in args.sources or sorted(SOURCES):
        scrape(key)


if __name__ == "__main__":
    main()
