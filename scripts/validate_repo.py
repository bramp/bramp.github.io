#!/usr/bin/env python3
"""Validate bramp.github.io formatting, configuration, workflows, and built output.

Sub-checks:
  --format-check        Verify LF line endings across repository text files.
  --analyze             Validate sites.json, compile Python scripts, and check workflow policy.
  --check-output <dir>  Verify generated projects/index.html and sitemap.xml match sites.json.

With no flags, runs --format-check and --analyze.
"""

from __future__ import annotations

import argparse
import json
import py_compile
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from generate_sitemap import (
    PROJECTS_SITEMAP_FILENAME,
    SITEMAP_NS,
    collect_project_urls,
    collect_sitemap_index_urls,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LINE_ENDING_EXTS = {".md", ".json", ".py", ".yml", ".yaml", ".html", ".txt"}
SKIP_DIRS = {".git", "public", "external", "bin", "__pycache__"}
REQUIRED_SITES_KEYS = ("domain", "github_user", "pages_sites")
SHA_PIN_RE = re.compile(r"uses:\s+[^\s@]+@[0-9a-f]{40}\s+#\s*v\S+")
UNTRUSTED_EVENT_TOKEN = "$" + "{{ github.event."


def check_line_endings(root: Path = REPO_ROOT) -> tuple[int, list[str]]:
    """Return (file_count, errors) for CRLF line endings in tracked text extensions."""
    count = 0
    errors: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in LINE_ENDING_EXTS:
            continue
        if SKIP_DIRS.intersection(path.relative_to(root).parts):
            continue
        count += 1
        if b"\r\n" in path.read_bytes():
            errors.append(f"{path.relative_to(root)}: contains CRLF line endings")
    return count, errors


def load_sites_config(sites_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse sites.json and verify required top-level keys."""
    if not sites_path.is_file():
        return None, [f"{sites_path.name}: file not found"]
    try:
        data = json.loads(sites_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return None, [f"{sites_path.name}: invalid JSON ({exc})"]
    if not isinstance(data, dict):
        return None, [f"{sites_path.name}: top-level JSON value must be an object"]
    missing = [key for key in REQUIRED_SITES_KEYS if key not in data]
    if missing:
        return None, [f"{sites_path.name}: missing required keys: {', '.join(missing)}"]
    errors: list[str] = []
    pages_sites = data.get("pages_sites")
    if not isinstance(pages_sites, list):
        return None, [f"{sites_path.name}: 'pages_sites' must be a list"]
    seen_repos: set[str] = set()
    for idx, site in enumerate(pages_sites):
        if not isinstance(site, dict):
            errors.append(f"{sites_path.name}: pages_sites[{idx}] must be an object")
            continue
        repo = site.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            errors.append(f"{sites_path.name}: pages_sites[{idx}] missing valid 'repo'")
            continue
        if repo in seen_repos:
            errors.append(f"{sites_path.name}: duplicate repo '{repo}' in pages_sites")
        seen_repos.add(repo)
        has_sitemap_path = False
        if "sitemap_path" in site and site["sitemap_path"] is not None:
            sitemap_path = site["sitemap_path"]
            if not isinstance(sitemap_path, str) or not sitemap_path.strip():
                errors.append(
                    f"{sites_path.name}: '{repo}' has invalid 'sitemap_path' (must be non-empty string)"
                )
            else:
                has_sitemap_path = True
        extra_paths = site.get("extra_paths")
        if has_sitemap_path and extra_paths:
            errors.append(
                f"{sites_path.name}: '{repo}' cannot specify both 'sitemap_path' and non-empty 'extra_paths'"
            )
    if errors:
        return None, errors
    return data, []


def check_python_syntax(scripts_dir: Path) -> tuple[int, list[str]]:
    """Compile all Python files in scripts_dir without leaving errors behind."""
    py_files = sorted(scripts_dir.glob("*.py"))
    errors: list[str] = []
    for path in py_files:
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"{path.relative_to(REPO_ROOT)}: syntax error ({exc.msg})")
    return len(py_files), errors


def check_workflows(wf_dir: Path) -> tuple[int, list[str]]:
    """Check GitHub Actions workflows for permissions, timeouts, SHA pins, and run safety."""
    if not wf_dir.is_dir():
        return 0, []
    wf_files = sorted(p for p in wf_dir.iterdir() if p.is_file() and p.suffix in (".yml", ".yaml"))
    errors: list[str] = []
    for wf in wf_files:
        rel = wf.relative_to(REPO_ROOT)
        text = wf.read_text(encoding="utf-8")
        if not re.search(r"^permissions:\s*\n\s+contents:\s*read\b", text, re.MULTILINE):
            errors.append(f"{rel}: missing top-level 'permissions: contents: read'")
        if "jobs:" in text:
            jobs_part = text.split("jobs:", 1)[1]
            job_blocks = re.split(r"(?m)^  ([a-zA-Z0-9_-]+):\s*$", jobs_part)
            for idx in range(1, len(job_blocks), 2):
                jname, jbody = job_blocks[idx], job_blocks[idx + 1]
                if "timeout-minutes:" not in jbody and not re.search(
                    r"(?m)^    uses:\s*\./", jbody
                ):
                    errors.append(f"{rel}: job '{jname}' missing timeout-minutes:")
        in_run_block = False
        run_indent = 0
        for ln_no, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if (
                (stripped.startswith("uses:") or stripped.startswith("- uses:"))
                and not re.search(r"uses:\s*\./", stripped)
                and not SHA_PIN_RE.search(line)
            ):
                errors.append(
                    f"{rel}:{ln_no}: action not pinned to 40-char SHA with # vX.Y.Z -> {stripped}"
                )
            if re.match(r"^\s*run:\s*", line):
                in_run_block = True
                run_indent = len(line) - len(line.lstrip())
                if UNTRUSTED_EVENT_TOKEN in line:
                    errors.append(f"{rel}:{ln_no}: untrusted github.event.* interpolation in run:")
                continue
            if in_run_block and stripped:
                cur_indent = len(line) - len(line.lstrip())
                if cur_indent <= run_indent:
                    in_run_block = False
                elif UNTRUSTED_EVENT_TOKEN in line:
                    errors.append(
                        f"{rel}:{ln_no}: untrusted github.event.* interpolation in run: block"
                    )
    return len(wf_files), errors


def _check_xml_locs(
    xml_path: Path, expected_root_tag: str, loc_xpath: str, expected_urls: list[str]
) -> tuple[int, list[str]]:
    if not xml_path.is_file():
        return 0, [f"{xml_path}: missing generated XML file"]
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError as exc:
        return 0, [f"{xml_path}: invalid XML ({exc})"]
    if root.tag != f"{{{SITEMAP_NS}}}{expected_root_tag}":
        return 0, [f"{xml_path}: expected root tag <{expected_root_tag}>, got {root.tag!r}"]
    found = [el.text.strip() for el in root.findall(loc_xpath) if el.text]
    missing = sorted(set(expected_urls) - set(found))
    extra = sorted(set(found) - set(expected_urls))
    errs: list[str] = []
    if len(found) != len(set(found)):
        errs.append(f"{xml_path}: contains duplicate <loc> entries")
    if missing or extra:
        errs.append(f"{xml_path}: URL mismatch (missing={missing}, extra={extra})")
    return len(found), errs


def check_output(out_dir: Path, sites_path: Path) -> tuple[int, list[str]]:
    """Verify generated projects page, sitemap.xml index, and sitemap-projects.xml."""
    config, errors = load_sites_config(sites_path)
    if config is None:
        return 0, errors

    proj_path = out_dir / "projects" / "index.html"
    if not proj_path.is_file() or proj_path.stat().st_size == 0:
        errors.append(f"{proj_path}: missing or empty generated projects page")
    else:
        domain = config["domain"]
        expected_canonical = f"https://{domain}/projects/"
        proj_html = proj_path.read_text(encoding="utf-8")
        if f'<link rel="canonical" href="{expected_canonical}">' not in proj_html:
            errors.append(f"{proj_path}: missing canonical link for {expected_canonical}")
        for label, needle in (
            ("meta description", '<meta name="description"'),
            ("og:title", 'property="og:title"'),
            ("og:description", 'property="og:description"'),
            ("og:url", 'property="og:url"'),
            ("twitter:card", 'name="twitter:card"'),
        ):
            if needle not in proj_html:
                errors.append(f"{proj_path}: missing {label}")
        ld_match = re.search(
            r"""<script[^>]+type=['"]application/ld\+json['"][^>]*>(.*?)</script>""",
            proj_html,
            re.IGNORECASE | re.DOTALL,
        )
        if not ld_match:
            errors.append(f"{proj_path}: missing JSON-LD script block")
        else:
            try:
                ld_data = json.loads(ld_match.group(1))
            except json.JSONDecodeError as exc:
                errors.append(f"{proj_path}: invalid JSON-LD ({exc})")
            else:
                if (
                    not isinstance(ld_data, dict)
                    or ld_data.get("@context") != "https://schema.org"
                    or not isinstance(ld_data.get("@graph"), list)
                    or not ld_data["@graph"]
                ):
                    errors.append(
                        f"{proj_path}: JSON-LD must have @context='https://schema.org' and non-empty @graph"
                    )

    _, idx_errors = _check_xml_locs(
        out_dir / "sitemap.xml",
        "sitemapindex",
        f"{{{SITEMAP_NS}}}sitemap/{{{SITEMAP_NS}}}loc",
        collect_sitemap_index_urls(config),
    )
    url_count, proj_errors = _check_xml_locs(
        out_dir / PROJECTS_SITEMAP_FILENAME,
        "urlset",
        f"{{{SITEMAP_NS}}}url/{{{SITEMAP_NS}}}loc",
        collect_project_urls(config),
    )
    errors.extend(idx_errors)
    errors.extend(proj_errors)
    return url_count, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--format-check",
        action="store_true",
        help="Check LF line endings across repository text files.",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Validate sites.json, Python syntax, and GitHub Actions workflows.",
    )
    parser.add_argument(
        "--check-output",
        type=Path,
        metavar="DIR",
        help="Verify generated projects/index.html and sitemap.xml inside DIR.",
    )
    args = parser.parse_args()

    run_format = args.format_check
    run_analyze = args.analyze
    run_output = args.check_output is not None
    if not (run_format or run_analyze or run_output):
        run_format = True
        run_analyze = True

    errors: list[str] = []
    summary_parts: list[str] = []

    if run_format:
        file_count, fmt_errors = check_line_endings(REPO_ROOT)
        errors.extend(fmt_errors)
        summary_parts.append(f"{file_count} files LF-checked")

    if run_analyze:
        _, sites_errors = load_sites_config(REPO_ROOT / "sites.json")
        py_count, py_errors = check_python_syntax(REPO_ROOT / "scripts")
        wf_count, wf_errors = check_workflows(REPO_ROOT / ".github" / "workflows")
        errors.extend(sites_errors)
        errors.extend(py_errors)
        errors.extend(wf_errors)
        summary_parts.append(f"sites.json, {py_count} Python, {wf_count} workflow files analyzed")

    if args.check_output is not None:
        url_count, out_errors = check_output(args.check_output, REPO_ROOT / "sites.json")
        errors.extend(out_errors)
        summary_parts.append(f"{args.check_output} output verified ({url_count} sitemap URLs)")

    print("Validated: " + "; ".join(summary_parts) + ".")
    if errors:
        print(f"FAILED with {len(errors)} error(s):")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("PASS: zero validation errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
