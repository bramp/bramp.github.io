#!/usr/bin/env python3
"""Verify all live bramp.net URLs, redirects, Go vanity imports, and sitemap."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from generate_sitemap import SITEMAP_NS, collect_urls

USER_AGENT = "bramp.github.io-url-checker/1.0"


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
    url: str, timeout: float, retries: int
) -> tuple[int | None, str | None, str]:
    last_err = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url, method="GET", headers={"User-Agent": USER_AGENT}
        )
        try:
            with _OPENER_NO_REDIRECT.open(req, timeout=timeout) as resp:
                body = resp.read(65536).decode("utf-8", errors="ignore")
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
                body = resp.read(65536).decode("utf-8", errors="ignore")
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


def check_sitemap(
    domain: str, expected_urls: list[str], timeout: float, retries: int
) -> CheckResult:
    url = f"https://{domain}/sitemap.xml"
    code, location, body = _fetch_no_redirect(url, timeout, retries)
    if code != 200:
        return CheckResult("seo", url, False, f"{code} ({location}) expected 200")
    try:
        root = ET.fromstring(body)
        found = [
            el.text.strip()
            for el in root.findall(f"{{{SITEMAP_NS}}}url/{{{SITEMAP_NS}}}loc")
            if el.text
        ]
    except ET.ParseError as err:
        return CheckResult("seo", url, False, f"invalid XML: {err}")

    missing = sorted(set(expected_urls) - set(found))
    extra = sorted(set(found) - set(expected_urls))
    if missing or extra:
        return CheckResult(
            "seo",
            url,
            False,
            f"mismatch (missing={missing}, extra={extra})",
        )
    return CheckResult("seo", url, True, f"200 valid XML ({len(found)} URLs)")


def run_checks(
    sites_path: Path, repos_path: Path, timeout: float, retries: int, workers: int
) -> int:
    config = json.loads(sites_path.read_text(encoding="utf-8"))
    domain: str = config["domain"]
    github_user: str = config["github_user"]
    expected_sitemap_urls = collect_urls(config)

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
            tasks.append(
                pool.submit(
                    check_status_200,
                    "pages-site",
                    f"https://{domain}/{repo}/",
                    timeout,
                    retries,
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
                        check_status_200,
                        "pages-subpage",
                        f"https://{domain}/{repo}/{extra.lstrip('/')}",
                        timeout,
                        retries,
                    )
                )

        # 5. Projects directory & Custom CNAME domains
        tasks.append(
            pool.submit(
                check_status_200,
                "pages-site",
                f"https://{domain}/projects/",
                timeout,
                retries,
            )
        )
        for entry in config["custom_domains"]:
            custom_url = entry["url"] if isinstance(entry, dict) else entry
            tasks.append(
                pool.submit(
                    check_status_200, "custom-domain", custom_url, timeout, retries
                )
            )

        # 6. SEO & Verification: robots.txt, sitemap.xml, keybase.txt, BingSiteAuth.xml
        tasks.append(pool.submit(check_robots, domain, timeout, retries))
        tasks.append(
            pool.submit(
                check_sitemap, domain, expected_sitemap_urls, timeout, retries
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

        results = [f.result() for f in as_completed(tasks)]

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
