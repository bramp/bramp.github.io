#!/usr/bin/env python3
"""Generate sitemap.xml for bramp.net GitHub Pages project sites from sites.json."""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def collect_urls(config: dict) -> list[str]:
    domain = config["domain"]
    urls: list[str] = [f"https://{domain}/projects/"]
    for site in config["pages_sites"]:
        if not site.get("sitemap", True):
            continue
        repo = site["repo"]
        urls.append(f"https://{domain}/{repo}/")
        for extra in site.get("extra_paths", []):
            extra_clean = extra.lstrip("/")
            urls.append(f"https://{domain}/{repo}/{extra_clean}")
    return urls


def generate_sitemap(sites_path: Path, output_path: Path) -> int:
    config = json.loads(sites_path.read_text(encoding="utf-8"))
    urls = collect_urls(config)

    ET.register_namespace("", SITEMAP_NS)
    urlset = ET.Element(f"{{{SITEMAP_NS}}}urlset")
    for url in urls:
        url_el = ET.SubElement(urlset, f"{{{SITEMAP_NS}}}url")
        loc_el = ET.SubElement(url_el, f"{{{SITEMAP_NS}}}loc")
        loc_el.text = url

    ET.indent(urlset, space="  ")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(urlset)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)
    # Ensure trailing newline
    output_path.write_text(
        output_path.read_text(encoding="utf-8").rstrip("\n") + "\n",
        encoding="utf-8",
    )
    return len(urls)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sites",
        type=Path,
        default=Path("sites.json"),
        help="Path to sites.json (default: sites.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("public/sitemap.xml"),
        help="Output sitemap.xml path (default: public/sitemap.xml)",
    )
    args = parser.parse_args()
    count = generate_sitemap(args.sites, args.output)
    print(f"Generated {args.output} with {count} URLs")


if __name__ == "__main__":
    main()
