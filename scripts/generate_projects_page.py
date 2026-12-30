#!/usr/bin/env python3
"""Generate public/projects/index.html from sites.json and external/repos.txt."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from urllib.parse import urlparse


def _parse_go_repos(repos_path: Path) -> list[tuple[str, str]]:
    repos: list[tuple[str, str]] = []
    if not repos_path.is_file():
        return repos
    for raw_line in repos_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        git_url = parts[0]
        pkg = parts[1] if len(parts) > 1 else Path(git_url).stem
        web_url = git_url[:-4] if git_url.endswith(".git") else git_url
        repos.append((pkg, web_url))
    return repos


def _render_card(
    title: str,
    href: str,
    display_url: str,
    description: str,
    repo_url: str | None,
) -> str:
    esc_title = html.escape(title)
    esc_href = html.escape(href, quote=True)
    esc_display = html.escape(display_url)
    esc_desc = html.escape(description)

    footer_parts = [f'<span class="url-label">{esc_display}</span>']
    if repo_url:
        esc_repo = html.escape(repo_url, quote=True)
        footer_parts.append(
            f'<a class="source-link" href="{esc_repo}">GitHub<span class="sr-only"> repository for {esc_title}</span></a>'
        )
    footer_html = "\n          ".join(footer_parts)

    return f"""      <article class="card">
        <h3><a class="card-link" href="{esc_href}">{esc_title}</a></h3>
        <p>{esc_desc}</p>
        <footer>
          {footer_html}
        </footer>
      </article>"""


def generate_projects_page(
    sites_path: Path, repos_path: Path, output_path: Path
) -> int:
    config = json.loads(sites_path.read_text(encoding="utf-8"))
    domain: str = config["domain"]
    github_user: str = config["github_user"]
    ga_id: str | None = config.get("google_analytics")

    analytics_html = ""
    if ga_id:
        esc_ga_id = html.escape(ga_id, quote=True)
        analytics_html = f"""
  <!-- Google tag (gtag.js) -->
  <script async src="https://www.googletagmanager.com/gtag/js?id={esc_ga_id}"></script>
  <script>
    window.dataLayer = window.dataLayer || [];
    function gtag() {{ dataLayer.push(arguments); }}
    gtag('js', new Date());
    gtag('config', '{esc_ga_id}', {{ content_group: 'projects' }});
  </script>"""

    page_title = f"Projects — {domain}"
    page_url = f"https://{domain}/projects/"
    page_desc = (
        f"Directory of interactive web apps, demos, and tools by Andrew Brampton hosted on {domain}."
    )
    esc_domain = html.escape(domain)
    esc_title = html.escape(page_title)
    esc_url = html.escape(page_url, quote=True)
    esc_desc = html.escape(page_desc, quote=True)

    list_entries: list[dict[str, object]] = []
    project_cards: list[str] = []
    for site in config["pages_sites"]:
        if not site.get("list", True):
            continue
        repo = site["repo"]
        site_title = site.get("title", repo)
        site_url = f"https://{domain}/{repo}/"
        site_desc = site.get("description", "")
        project_cards.append(
            _render_card(
                title=site_title,
                href=site_url,
                display_url=f"{domain}/{repo}/",
                description=site_desc,
                repo_url=f"https://github.com/{github_user}/{repo}",
            )
        )
        item: dict[str, object] = {
            "@type": "ListItem",
            "position": len(list_entries) + 1,
            "name": site_title,
            "url": site_url,
        }
        if site_desc:
            item["description"] = site_desc
        list_entries.append(item)

    subdomain_cards: list[str] = []
    for site in config["custom_domains"]:
        if not site.get("list", False):
            continue
        url = site["url"]
        host = urlparse(url).netloc
        repo = site.get("repo")
        site_title = site.get("title", host)
        site_desc = site.get("description", "")
        subdomain_cards.append(
            _render_card(
                title=site_title,
                href=url,
                display_url=host,
                description=site_desc,
                repo_url=f"https://github.com/{github_user}/{repo}" if repo else None,
            )
        )
        item = {
            "@type": "ListItem",
            "position": len(list_entries) + 1,
            "name": site_title,
            "url": url,
        }
        if site_desc:
            item["description"] = site_desc
        list_entries.append(item)

    person_id = f"https://{domain}/#person"
    website_id = f"https://{domain}/#website"
    webpage_id = f"{page_url}#webpage"
    ld_data = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Person",
                "@id": person_id,
                "name": "Andrew Brampton",
                "url": f"https://blog.{domain}/",
                "sameAs": [
                    f"https://github.com/{github_user}",
                    f"https://blog.{domain}/",
                    f"https://{domain}/curriculum-vitae/",
                ],
            },
            {
                "@type": "WebSite",
                "@id": website_id,
                "name": domain,
                "url": page_url,
                "author": {"@id": person_id},
            },
            {
                "@type": "CollectionPage",
                "@id": webpage_id,
                "url": page_url,
                "name": page_title,
                "description": page_desc,
                "isPartOf": {"@id": website_id},
                "author": {"@id": person_id},
                "mainEntity": {
                    "@type": "ItemList",
                    "numberOfItems": len(list_entries),
                    "itemListElement": list_entries,
                },
            },
        ],
    }
    json_ld = json.dumps(ld_data, indent=2, ensure_ascii=False).replace("</", r"<\/")

    go_items: list[str] = []
    for pkg, web_url in _parse_go_repos(repos_path):
        esc_pkg = html.escape(f"{domain}/{pkg}")
        esc_repo_url = html.escape(web_url, quote=True)
        go_items.append(f'        <li><a href="{esc_repo_url}"><code>{esc_pkg}</code></a></li>')

    projects_html = "\n".join(project_cards)
    subdomains_html = "\n".join(subdomain_cards)
    go_html = "\n".join(go_items)

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{esc_title}</title>
  <meta name="description" content="{esc_desc}">
  <link rel="canonical" href="{esc_url}">
  <link rel="icon" href="/favicon.ico">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{esc_domain}">
  <meta property="og:title" content="{esc_title}">
  <meta property="og:description" content="{esc_desc}">
  <meta property="og:url" content="{esc_url}">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{esc_title}">
  <meta name="twitter:description" content="{esc_desc}">
  <script type="application/ld+json">
{json_ld}
  </script>{analytics_html}
  <style>
    :root {{
      --bg-light: #f8fafc;
      --bg-dark: #0f172a;
      --surface-light: #ffffff;
      --surface-dark: #1e293b;
      --border-light: #e2e8f0;
      --border-dark: #334155;
      --text-light: #0f172a;
      --text-dark: #f1f5f9;
      --muted-light: #475569;
      --muted-dark: #94a3b8;
      --accent-light: #1d4ed8;
      --accent-dark: #60a5fa;

      --bg: var(--bg-light);
      --surface: var(--surface-light);
      --border: var(--border-light);
      --text: var(--text-light);
      --muted: var(--muted-light);
      --accent: var(--accent-light);

      @media (prefers-color-scheme: dark) {{
        --bg: var(--bg-dark);
        --surface: var(--surface-dark);
        --border: var(--border-dark);
        --text: var(--text-dark);
        --muted: var(--muted-dark);
        --accent: var(--accent-dark);
      }}

      @supports (color: light-dark(white, black)) {{
        --bg: light-dark(var(--bg-light), var(--bg-dark));
        --surface: light-dark(var(--surface-light), var(--surface-dark));
        --border: light-dark(var(--border-light), var(--border-dark));
        --text: light-dark(var(--text-light), var(--text-dark));
        --muted: light-dark(var(--muted-light), var(--muted-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
      }}

      color-scheme: light dark;
      accent-color: var(--accent);
    }}

    *, *::before, *::after {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      background-color: var(--bg);
      color: var(--text);
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5;
    }}

    .container {{
      inline-size: min(100% - 2rem, 68rem);
      margin-inline: auto;
    }}

    .site-header {{
      padding-block: 2.5rem 1.5rem;
      border-block-end: 1px solid var(--border);
    }}

    .site-header h1 {{
      margin: 0 0 0.5rem;
      font-size: clamp(1.75rem, 3vw, 2.25rem);
      letter-spacing: -0.02em;
    }}

    .site-header p {{
      margin: 0;
      color: var(--muted);
      max-inline-size: 60ch;
    }}

    .top-nav {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.75rem 1.25rem;
      margin-block-start: 1rem;
      font-size: 0.95rem;
    }}

    .top-nav a {{
      color: var(--accent);
      text-decoration: none;
    }}

    .top-nav a:hover {{
      text-decoration: underline;
    }}

    main {{
      padding-block: 2rem 3.5rem;
      display: grid;
      gap: 2.75rem;
    }}

    section h2 {{
      margin: 0 0 1rem;
      font-size: 1.25rem;
      letter-spacing: -0.01em;
    }}

    .card-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 18rem), 1fr));
      gap: 1rem;
    }}

    .card {{
      grid-row: span 3;
      display: grid;
      grid-template-rows: auto 1fr auto;
      grid-template-rows: subgrid;
      gap: 0.5rem;
      padding: 1.15rem 1.25rem;
      background-color: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      transition: border-color 140ms ease, transform 140ms ease;
    }}

    .card:has(a.card-link) {{
      position: relative;
    }}

    .card:has(a.card-link) a:not(.card-link) {{
      position: relative;
      z-index: 1;
    }}

    .card a.card-link {{
      color: inherit;
      text-decoration: none;
    }}

    .card a.card-link::after {{
      content: "";
      position: absolute;
      inset: 0;
    }}

    .card a.card-link:focus-visible {{
      outline: none;
    }}

    .card:has(a.card-link:hover) {{
      border-color: var(--accent);
      transform: translateY(-2px);
    }}

    .card:has(a.card-link:focus-visible) {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}

    .card h3 {{
      margin: 0;
      font-size: 1.05rem;
      line-height: 1.3;
    }}

    .card p {{
      margin: 0;
      color: var(--muted);
      font-size: 0.92rem;
    }}

    .card footer {{
      display: flex;
      flex-wrap: wrap;
      align-items: safe center;
      justify-content: space-between;
      gap: 0.5rem;
      padding-block-start: 0.5rem;
      border-block-start: 1px solid var(--border);
      font-size: 0.82rem;
    }}

    .url-label {{
      color: var(--muted);
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      min-inline-size: 0;
      overflow-wrap: anywhere;
    }}

    .source-link {{
      color: var(--accent);
      text-decoration: none;
      font-weight: 500;
    }}

    .source-link:hover {{
      text-decoration: underline;
    }}

    .go-list {{
      display: flex;
      flex-wrap: wrap;
      flex-wrap: balance;
      gap: 0.5rem 0.75rem;
      list-style: none;
      margin: 0;
      padding: 0;
    }}

    .go-list a {{
      display: inline-block;
      padding: 0.35rem 0.65rem;
      background-color: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.5rem;
      color: var(--accent);
      text-decoration: none;
      font-size: 0.88rem;
    }}

    .go-list a:hover {{
      border-color: var(--accent);
    }}

    .site-footer {{
      padding-block: 1.5rem 2.5rem;
      border-block-start: 1px solid var(--border);
      color: var(--muted);
      font-size: 0.88rem;
    }}

    .site-footer a {{
      color: var(--accent);
      text-decoration: none;
    }}

    .site-footer a:hover {{
      text-decoration: underline;
    }}

    .sr-only {{
      position: absolute;
      inline-size: 1px;
      block-size: 1px;
      padding: 0;
      margin: -1px;
      overflow: clip;
      clip-path: inset(50%);
      white-space: nowrap;
      border: 0;
    }}

    @media (prefers-reduced-motion: reduce) {{
      .card {{
        transition: none;
      }}
      .card:has(a.card-link:hover) {{
        transform: none;
      }}
    }}
  </style>
</head>
<body>
  <header class="site-header">
    <div class="container">
      <h1>Projects</h1>
      <p>Interactive web apps, visualizations, demos, and tools by Andrew Brampton.</p>
      <nav class="top-nav" aria-label="Primary">
        <a href="https://blog.{html.escape(domain)}/">Blog</a>
        <a href="https://github.com/{html.escape(github_user)}">GitHub</a>
        <a href="https://{html.escape(domain)}/curriculum-vitae/">CV</a>
      </nav>
    </div>
  </header>

  <main class="container">
    <section aria-labelledby="bramp-net-projects">
      <h2 id="bramp-net-projects">Hosted on {html.escape(domain)}</h2>
      <div class="card-grid">
{projects_html}
      </div>
    </section>

    <section aria-labelledby="subdomain-projects">
      <h2 id="subdomain-projects">Standalone Sites</h2>
      <div class="card-grid">
{subdomains_html}
      </div>
    </section>

    <section aria-labelledby="go-packages">
      <h2 id="go-packages">Go Packages ({html.escape(domain)}/...)</h2>
      <ul class="go-list">
{go_html}
      </ul>
    </section>
  </main>

  <footer class="site-footer">
    <div class="container">
      By Andrew Brampton · <a href="https://blog.{html.escape(domain)}/">blog.{html.escape(domain)}</a> · <a href="https://github.com/{html.escape(github_user)}">github.com/{html.escape(github_user)}</a>
    </div>
  </footer>
</body>
</html>
"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")
    return len(project_cards) + len(subdomain_cards)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sites", type=Path, default=Path("sites.json"))
    parser.add_argument("--repos", type=Path, default=Path("external/repos.txt"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("public/projects/index.html"),
    )
    args = parser.parse_args()
    count = generate_projects_page(args.sites, args.repos, args.output)
    print(f"Generated {args.output} with {count} projects")


if __name__ == "__main__":
    main()
