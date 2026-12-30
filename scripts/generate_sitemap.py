#!/usr/bin/env python3
"""Generate sitemap.xml (index) and sitemap-projects.xml (urlset) from sites.json."""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
PROJECTS_SITEMAP_FILENAME = "sitemap-projects.xml"


def collect_project_urls(config: dict[str, Any]) -> list[str]:
    """Collect URLs for single-site pages included in sitemap-projects.xml."""
    domain: str = config["domain"]
    urls: list[str] = [f"https://{domain}/projects/"]
    for site in config["pages_sites"]:
        if not site.get("sitemap", True) or site.get("sitemap_path"):
            continue
        repo: str = site["repo"]
        urls.append(f"https://{domain}/{repo}/")
        for extra in site.get("extra_paths", []):
            extra_clean = str(extra).lstrip("/")
            urls.append(f"https://{domain}/{repo}/{extra_clean}")
    return urls


def collect_child_sitemaps(config: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (repo, sitemap_url) pairs for sites declaring their own sitemap_path."""
    domain: str = config["domain"]
    children: list[tuple[str, str]] = []
    for site in config["pages_sites"]:
        if not site.get("sitemap", True):
            continue
        sitemap_path = site.get("sitemap_path")
        if not isinstance(sitemap_path, str) or not sitemap_path.strip():
            continue
        repo: str = site["repo"]
        clean_path = sitemap_path.strip().lstrip("/")
        children.append((repo, f"https://{domain}/{repo}/{clean_path}"))
    return children


def collect_sitemap_index_urls(
    config: dict[str, Any],
    projects_sitemap_name: str = PROJECTS_SITEMAP_FILENAME,
) -> list[str]:
    """Collect all sitemap URLs referenced in the root sitemap.xml index."""
    domain: str = config["domain"]
    return [
        f"https://{domain}/{projects_sitemap_name}",
        *(url for _, url in collect_child_sitemaps(config)),
    ]


def _write_xml(root: ET.Element, output_path: Path) -> None:
    ET.register_namespace("", SITEMAP_NS)
    ET.indent(root, space="  ")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output_path, encoding="utf-8", xml_declaration=True)
    output_path.write_text(
        output_path.read_text(encoding="utf-8").rstrip("\n") + "\n",
        encoding="utf-8",
    )


def generate_sitemap(
    sites_path: Path,
    output_path: Path,
    projects_output_path: Path | None = None,
) -> tuple[int, int]:
    """Write sitemap-projects.xml (<urlset>) and sitemap.xml (<sitemapindex>)."""
    config: dict[str, Any] = json.loads(sites_path.read_text(encoding="utf-8"))
    projects_path = projects_output_path or (output_path.parent / PROJECTS_SITEMAP_FILENAME)

    project_urls = collect_project_urls(config)
    urlset = ET.Element(f"{{{SITEMAP_NS}}}urlset")
    for url in project_urls:
        url_el = ET.SubElement(urlset, f"{{{SITEMAP_NS}}}url")
        loc_el = ET.SubElement(url_el, f"{{{SITEMAP_NS}}}loc")
        loc_el.text = url
    _write_xml(urlset, projects_path)

    index_urls = collect_sitemap_index_urls(config, projects_path.name)
    sitemapindex = ET.Element(f"{{{SITEMAP_NS}}}sitemapindex")
    for sitemap_url in index_urls:
        sitemap_el = ET.SubElement(sitemapindex, f"{{{SITEMAP_NS}}}sitemap")
        loc_el = ET.SubElement(sitemap_el, f"{{{SITEMAP_NS}}}loc")
        loc_el.text = sitemap_url
    _write_xml(sitemapindex, output_path)

    return len(index_urls), len(project_urls)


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
        help="Output sitemap index path (default: public/sitemap.xml)",
    )
    parser.add_argument(
        "--projects-output",
        type=Path,
        default=None,
        help="Output projects urlset path (default: <output dir>/sitemap-projects.xml)",
    )
    args = parser.parse_args()
    projects_path = args.projects_output or (args.output.parent / PROJECTS_SITEMAP_FILENAME)
    index_count, project_count = generate_sitemap(args.sites, args.output, projects_path)
    print(f"Generated {projects_path} with {project_count} URLs")
    print(f"Generated {args.output} with {index_count} sitemaps")


if __name__ == "__main__":
    main()
