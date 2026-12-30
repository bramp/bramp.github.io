#!/usr/bin/env python3
"""Verify all live bramp.net URLs, redirects, Go vanity imports, and sitemap."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from generate_sitemap import (
    PROJECTS_SITEMAP_FILENAME,
    SITEMAP_NS,
    collect_child_sitemaps,
    collect_project_urls,
    collect_sitemap_index_urls,
)

USER_AGENT = "bramp.github.io-url-checker/1.0"
MAX_BODY_BYTES = 262144
MAX_SITEMAP_BYTES = 4 * 1024 * 1024
_UA_RE = re.compile(r"\bUA-\d+-\d+\b")
_GA4_RE = re.compile(r"\bG-[A-Z0-9]{6,15}\b")
_GTM_RE = re.compile(r"\bGTM-[A-Z0-9]{5,12}\b")
_W3C_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2}))?$"
)
_JSON_LD_RE = re.compile(
    r"""<script[^>]+type=['"]application/ld\+json['"][^>]*>(.*?)</script>""",
    re.IGNORECASE | re.DOTALL,
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


_OPENER_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


@dataclass(frozen=True)
class CheckResult:
    category: str
    label: str
    ok: bool
    detail: str


def _fetch_no_redirect(
    url: str, timeout: float, retries: int, *, max_bytes: int = MAX_BODY_BYTES
) -> tuple[int | None, str | None, str]:
    last_err = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url, method="GET", headers={"User-Agent": USER_AGENT}
        )
        try:
            with _OPENER_NO_REDIRECT.open(req, timeout=timeout) as resp:
                body = resp.read(max_bytes).decode("utf-8", errors="ignore")
                return resp.status, None, body
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Location"), ""
        except Exception as err:  # noqa: BLE001
            last_err = str(err)
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    return None, last_err, ""


def _fetch_follow(url: str, timeout: float, retries: int) -> tuple[int | None, str, str]:
    last_err = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url, method="GET", headers={"User-Agent": USER_AGENT}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(MAX_BODY_BYTES).decode("utf-8", errors="ignore")
                return resp.status, resp.geturl(), body
        except urllib.error.HTTPError as err:
            return err.code, err.geturl(), ""
        except Exception as err:  # noqa: BLE001
            last_err = str(err)
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    return None, last_err, ""


def _parse_go_repos(repos_file: Path) -> list[tuple[str, str]]:
    repos: list[tuple[str, str]] = []
    for raw_line in repos_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        url = parts[0]
        directory = parts[1] if len(parts) > 1 else Path(url).stem
        repos.append((url, directory))
    return repos


def check_redirect(
    category: str,
    url: str,
    expected_statuses: set[int],
    expected_location: str,
    timeout: float,
    retries: int,
    *,
    allow_http_or_https: bool = False,
) -> CheckResult:
    code, location, _ = _fetch_no_redirect(url, timeout, retries)
    valid_locations = {expected_location}
    if allow_http_or_https and expected_location.startswith("https://"):
        valid_locations.add("http://" + expected_location[len("https://") :])

    ok = code in expected_statuses and (location in valid_locations)
    detail = f"{code} -> {location}" if location else f"{code}"
    if not ok:
        detail += f" (expected {sorted(expected_statuses)} -> {expected_location})"
    return CheckResult(category, url, ok, detail)


def check_status_200(
    category: str, url: str, timeout: float, retries: int
) -> CheckResult:
    code, location, _ = _fetch_no_redirect(url, timeout, retries)
    ok = code == 200
    detail = f"{code}" + (f" -> {location}" if location else "")
    if not ok:
        detail += " (expected 200)"
    return CheckResult(category, url, ok, detail)


def check_analytics(
    url: str,
    body: str,
    expected_id: str | bool,
    expected_content_group: str | None,
    default_ga_id: str | None,
) -> CheckResult:
    if expected_id is False:
        return CheckResult("analytics", url, True, "exempt")

    if not isinstance(expected_id, str) or not expected_id:
        return CheckResult("analytics", url, False, f"invalid analytics config: {expected_id!r}")

    found_ua = sorted(set(_UA_RE.findall(body)))
    found_ga4 = sorted(set(_GA4_RE.findall(body)))
    found_gtm = sorted(set(_GTM_RE.findall(body)))
    issues: list[str] = []

    if found_ua:
        issues.append(f"legacy UA={found_ua}")

    if expected_id.startswith("G-"):
        gtag_src = f"googletagmanager.com/gtag/js?id={expected_id}"
        if gtag_src not in body:
            issues.append(f"missing gtag.js ({expected_id})")
        config_pat = re.compile(
            rf"""['"]config['"]\s*,\s*['"]{re.escape(expected_id)}['"]"""
        )
        if not config_pat.search(body):
            issues.append(f"missing config call for {expected_id}")
        if expected_id == default_ga_id and expected_content_group:
            group_pat = re.compile(
                rf"""['"]?content_group['"]?\s*:\s*['"]{re.escape(expected_content_group)}['"]"""
            )
            if not group_pat.search(body):
                issues.append(f"missing content_group '{expected_content_group}'")
    elif expected_id.startswith("GTM-"):
        if "googletagmanager.com/gtm.js" not in body:
            issues.append("missing gtm.js")
        if expected_id not in body:
            issues.append(f"missing GTM container {expected_id}")
    else:
        issues.append(f"unsupported analytics ID format: {expected_id}")

    if not issues:
        extra = (
            f" (content_group={expected_content_group})"
            if expected_id == default_ga_id and expected_content_group
            else ""
        )
        return CheckResult("analytics", url, True, f"{expected_id} OK{extra}")

    found_parts = []
    if found_ga4:
        found_parts.append(f"GA4={found_ga4}")
    if found_gtm:
        found_parts.append(f"GTM={found_gtm}")
    if found_ua:
        found_parts.append(f"UA={found_ua}")
    found_summary = ", ".join(found_parts) if found_parts else "no Google Analytics tag found"
    return CheckResult(
        "analytics", url, False, f"{'; '.join(issues)} [found: {found_summary}]"
    )


def check_projects_seo(url: str, body: str) -> CheckResult:
    issues: list[str] = []
    canonical_pat = re.compile(
        rf"""<link[^>]+rel=['"]canonical['"][^>]+href=['"]{re.escape(url)}['"]|<link[^>]+href=['"]{re.escape(url)}['"][^>]+rel=['"]canonical['"]""",
        re.IGNORECASE,
    )
    if not canonical_pat.search(body):
        issues.append(f"missing canonical ({url})")
    if not re.search(r"""<meta[^>]+name=['"]description['"]""", body, re.IGNORECASE):
        issues.append("missing meta description")
    for prop in ("og:title", "og:description", "og:url"):
        if not re.search(rf"""property=['"]{re.escape(prop)}['"]""", body, re.IGNORECASE):
            issues.append(f"missing {prop}")
    if not re.search(r"""name=['"]twitter:card['"]""", body, re.IGNORECASE):
        issues.append("missing twitter:card")
    ld_match = _JSON_LD_RE.search(body)
    if not ld_match:
        issues.append("missing JSON-LD")
    else:
        try:
            ld_data = json.loads(ld_match.group(1))
        except json.JSONDecodeError as err:
            issues.append(f"invalid JSON-LD ({err})")
        else:
            if (
                not isinstance(ld_data, dict)
                or ld_data.get("@context") != "https://schema.org"
                or not isinstance(ld_data.get("@graph"), list)
                or not ld_data["@graph"]
            ):
                issues.append("JSON-LD missing schema.org @graph")
    if issues:
        return CheckResult("seo", url, False, "; ".join(issues))
    return CheckResult("seo", url, True, "200 canonical, meta, OG, Twitter, JSON-LD OK")


def check_page_and_analytics(
    category: str,
    url: str,
    timeout: float,
    retries: int,
    expected_id: str | bool | None,
    expected_content_group: str | None,
    default_ga_id: str | None,
    *,
    verify_projects_seo: bool = False,
) -> list[CheckResult]:
    code, location, body = _fetch_no_redirect(url, timeout, retries)
    ok = code == 200
    detail = f"{code}" + (f" -> {location}" if location else "")
    if not ok:
        detail += " (expected 200)"
    results = [CheckResult(category, url, ok, detail)]

    if expected_id is False:
        results.append(CheckResult("analytics", url, True, "exempt"))
    elif ok and expected_id is not None:
        results.append(
            check_analytics(url, body, expected_id, expected_content_group, default_ga_id)
        )
    elif not ok and expected_id is not None:
        results.append(CheckResult("analytics", url, False, f"skipped (HTTP {code})"))

    if verify_projects_seo:
        if ok:
            results.append(check_projects_seo(url, body))
        else:
            results.append(CheckResult("seo", url, False, f"skipped (HTTP {code})"))

    return results


def check_go_vanity(
    domain: str, git_url: str, pkg: str, timeout: float, retries: int
) -> CheckResult:
    url = f"https://{domain}/{pkg}?go-get=1"
    code, final_url, body = _fetch_follow(url, timeout, retries)
    expected_meta = f'content="{domain}/{pkg} git {git_url}"'
    ok = code == 200 and expected_meta in body
    if ok:
        detail = f"200 go-import OK ({final_url})"
    else:
        detail = f"{code} missing {expected_meta!r} ({final_url})"
    return CheckResult("go-vanity", url, ok, detail)


def check_keybase(domain: str, timeout: float, retries: int) -> CheckResult:
    url = f"https://{domain}/keybase.txt"
    code, location, body = _fetch_no_redirect(url, timeout, retries)
    ok = code == 200 and "https://keybase.io/bramp" in body and "BEGIN PGP MESSAGE" in body
    detail = "200 keybase proof valid" if ok else f"{code} ({location}) missing keybase proof"
    return CheckResult("verification", url, ok, detail)


def check_robots(domain: str, timeout: float, retries: int) -> CheckResult:
    url = f"https://{domain}/robots.txt"
    code, location, body = _fetch_no_redirect(url, timeout, retries)
    expected = f"Sitemap: https://{domain}/sitemap.xml"
    ok = code == 200 and expected in body
    detail = "200 sitemap directive present" if ok else f"{code} ({location}) missing {expected!r}"
    return CheckResult("seo", url, ok, detail)


def _fetch_xml_root(
    url: str, expected_root_tag: str, timeout: float, retries: int
) -> tuple[ET.Element | None, str]:
    code, location, body = _fetch_no_redirect(url, timeout, retries, max_bytes=MAX_SITEMAP_BYTES)
    if code != 200:
        return None, f"{code} ({location}) expected 200"
    try:
        root = ET.fromstring(body)
    except ET.ParseError as err:
        return None, f"invalid XML: {err}"
    if root.tag != f"{{{SITEMAP_NS}}}{expected_root_tag}":
        return None, f"expected root tag <{expected_root_tag}>, got {root.tag!r}"
    return root, ""


def _fetch_xml_locs(
    url: str, expected_root_tag: str, loc_xpath: str, timeout: float, retries: int
) -> tuple[list[str] | None, str]:
    root, err = _fetch_xml_root(url, expected_root_tag, timeout, retries)
    if root is None:
        return None, err
    found = [el.text.strip() for el in root.findall(loc_xpath) if el.text]
    return found, ""


def check_sitemap_index(
    url: str, expected_sitemaps: list[str], timeout: float, retries: int
) -> CheckResult:
    found, err = _fetch_xml_locs(
        url, "sitemapindex", f"{{{SITEMAP_NS}}}sitemap/{{{SITEMAP_NS}}}loc", timeout, retries
    )
    if found is None:
        return CheckResult("seo", url, False, err)
    missing = sorted(set(expected_sitemaps) - set(found))
    extra = sorted(set(found) - set(expected_sitemaps))
    if missing or extra:
        return CheckResult("seo", url, False, f"mismatch (missing={missing}, extra={extra})")
    return CheckResult("seo", url, True, f"200 valid sitemapindex ({len(found)} sitemaps)")


def check_urlset_sitemap(
    url: str, expected_urls: list[str], timeout: float, retries: int
) -> CheckResult:
    found, err = _fetch_xml_locs(
        url, "urlset", f"{{{SITEMAP_NS}}}url/{{{SITEMAP_NS}}}loc", timeout, retries
    )
    if found is None:
        return CheckResult("seo", url, False, err)
    missing = sorted(set(expected_urls) - set(found))
    extra = sorted(set(found) - set(expected_urls))
    if missing or extra:
        return CheckResult("seo", url, False, f"mismatch (missing={missing}, extra={extra})")
    return CheckResult("seo", url, True, f"200 valid urlset ({len(found)} URLs)")


def check_child_sitemap(
    url: str, required_prefix: str, timeout: float, retries: int
) -> CheckResult:
    root, err = _fetch_xml_root(url, "urlset", timeout, retries)
    if root is None:
        return CheckResult("seo", url, False, err)
    url_els = root.findall(f"{{{SITEMAP_NS}}}url")
    found = [
        loc.text.strip()
        for url_el in url_els
        if (loc := url_el.find(f"{{{SITEMAP_NS}}}loc")) is not None and loc.text
    ]
    if not found:
        return CheckResult("seo", url, False, "empty child sitemap")
    out_of_scope = sorted(u for u in found if not u.startswith(required_prefix))
    if out_of_scope:
        return CheckResult(
            "seo", url, False, f"out-of-scope URLs (sample={out_of_scope[:3]})"
        )
    if required_prefix not in found:
        return CheckResult("seo", url, False, f"missing root URL {required_prefix!r}")
    invalid_lastmod: list[str] = []
    lastmod_count = 0
    for url_el in url_els:
        lm_el = url_el.find(f"{{{SITEMAP_NS}}}lastmod")
        if lm_el is None:
            continue
        lm_text = (lm_el.text or "").strip()
        lastmod_count += 1
        if not _W3C_DATETIME_RE.match(lm_text):
            invalid_lastmod.append(lm_text)
    if invalid_lastmod:
        return CheckResult(
            "seo",
            url,
            False,
            f"invalid <lastmod> format (sample={invalid_lastmod[:3]})",
        )
    lastmod_note = f", {lastmod_count} lastmod OK" if lastmod_count else ""
    return CheckResult(
        "seo", url, True, f"200 valid child urlset ({len(found)} URLs{lastmod_note})"
    )


def run_checks(
    sites_path: Path, repos_path: Path, timeout: float, retries: int, workers: int
) -> int:
    config = json.loads(sites_path.read_text(encoding="utf-8"))
    domain: str = config["domain"]
    github_user: str = config["github_user"]
    default_ga_id: str | None = config.get("google_analytics")
    expected_project_urls = collect_project_urls(config)
    expected_index_urls = collect_sitemap_index_urls(config)
    child_sitemaps = collect_child_sitemaps(config)

    tasks = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # 1. Root redirect
        root_cfg = config["root_redirect"]
        tasks.append(
            pool.submit(
                check_redirect,
                "root-redirect",
                f"https://{domain}/",
                {int(root_cfg["status"])},
                root_cfg["location"],
                timeout,
                retries,
            )
        )

        # 2. Legacy blog redirects
        blog_base = root_cfg["location"].rstrip("/")
        for path in config["legacy_blog_redirects"]:
            tasks.append(
                pool.submit(
                    check_redirect,
                    "blog-redirect",
                    f"https://{domain}{path}",
                    {301, 302},
                    f"{blog_base}{path}",
                    timeout,
                    retries,
                )
            )

        # 3. Go vanity redirects
        for git_url, pkg in _parse_go_repos(repos_path):
            tasks.append(
                pool.submit(check_go_vanity, domain, git_url, pkg, timeout, retries)
            )

        # 4. Migrated GitHub Pages sites + bramp.github.io 301 redirects
        for site in config["pages_sites"]:
            repo = site["repo"]
            expected_analytics = site.get("analytics", default_ga_id)
            tasks.append(
                pool.submit(
                    check_page_and_analytics,
                    "pages-site",
                    f"https://{domain}/{repo}/",
                    timeout,
                    retries,
                    expected_analytics,
                    repo,
                    default_ga_id,
                )
            )
            tasks.append(
                pool.submit(
                    check_redirect,
                    "github-io-redirect",
                    f"https://{github_user}.github.io/{repo}/",
                    {301},
                    f"https://{domain}/{repo}/",
                    timeout,
                    retries,
                    allow_http_or_https=True,
                )
            )
            for extra in site.get("extra_paths", []):
                tasks.append(
                    pool.submit(
                        check_page_and_analytics,
                        "pages-subpage",
                        f"https://{domain}/{repo}/{extra.lstrip('/')}",
                        timeout,
                        retries,
                        expected_analytics,
                        repo,
                        default_ga_id,
                    )
                )

        # 5. Projects directory & Custom CNAME domains
        tasks.append(
            pool.submit(
                check_page_and_analytics,
                "pages-site",
                f"https://{domain}/projects/",
                timeout,
                retries,
                default_ga_id,
                "projects",
                default_ga_id,
                verify_projects_seo=True,
            )
        )
        for entry in config["custom_domains"]:
            custom_url = entry["url"] if isinstance(entry, dict) else entry
            tasks.append(
                pool.submit(
                    check_status_200, "custom-domain", custom_url, timeout, retries
                )
            )

        # 6. SEO & Verification: robots.txt, sitemap.xml index, child sitemaps, keybase.txt, BingSiteAuth.xml
        tasks.append(pool.submit(check_robots, domain, timeout, retries))
        tasks.append(
            pool.submit(
                check_sitemap_index,
                f"https://{domain}/sitemap.xml",
                expected_index_urls,
                timeout,
                retries,
            )
        )
        tasks.append(
            pool.submit(
                check_urlset_sitemap,
                f"https://{domain}/{PROJECTS_SITEMAP_FILENAME}",
                expected_project_urls,
                timeout,
                retries,
            )
        )
        for repo, child_url in child_sitemaps:
            tasks.append(
                pool.submit(
                    check_child_sitemap,
                    child_url,
                    f"https://{domain}/{repo}/",
                    timeout,
                    retries,
                )
            )
        tasks.append(pool.submit(check_keybase, domain, timeout, retries))
        tasks.append(
            pool.submit(
                check_status_200,
                "verification",
                f"https://{domain}/BingSiteAuth.xml",
                timeout,
                retries,
            )
        )

        results: list[CheckResult] = []
        for future in as_completed(tasks):
            item = future.result()
            if isinstance(item, list):
                results.extend(item)
            else:
                results.append(item)

    results.sort(key=lambda r: (r.category, r.label))
    failures = [r for r in results if not r.ok]

    current_cat = None
    for res in results:
        if res.category != current_cat:
            current_cat = res.category
            print(f"\n[{current_cat}]")
        mark = "PASS" if res.ok else "FAIL"
        print(f"  {mark}  {res.label}  ({res.detail})")

    print(
        f"\nSummary: {len(results) - len(failures)}/{len(results)} passed, "
        f"{len(failures)} failed"
    )
    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sites", type=Path, default=Path("sites.json"))
    parser.add_argument("--repos", type=Path, default=Path("external/repos.txt"))
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    sys.exit(run_checks(args.sites, args.repos, args.timeout, args.retries, args.workers))


if __name__ == "__main__":
    main()
