#!/usr/bin/env python3
"""
Framer Export — Convert any Framer site to a self-hosted HTML zip.

Usage:
    python3 framer_export.py https://example.framer.website
    python3 framer_export.py https://mycustomdomain.com --max-pages 50
"""

import argparse
import hashlib
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

FRAMER_CDN_DOMAINS = {
    "framerusercontent.com",
    "app.framerstatic.com",
    "fonts.gstatic.com",
    "fonts.googleapis.com",
}

ASSET_EXTENSIONS = {
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico",
    ".mp4", ".webm", ".ogg", ".mp3", ".wav",
    ".json", ".xml", ".pdf",
}

SKIP_DOMAINS = {
    "www.googletagmanager.com",
    "www.google-analytics.com",
    "events.framer.com",
    "cdn.debugbear.com",
    "js.sentry-cdn.com",
    "cdn.shopify.com",
    "us.i.posthog.com",
}

TEXT_ASSET_EXTENSIONS = {".css", ".js", ".mjs", ".json", ".svg", ".xml"}

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
})

CDN_URL_RE = re.compile(
    r'https?://(?:' + '|'.join(re.escape(d) for d in FRAMER_CDN_DOMAINS) + r')'
    r'/[^\s"\'<>)`\],;}{]+'
)


class FramerExporter:
    def __init__(self, url, output_dir=None, max_pages=300, workers=10):
        parsed = urlparse(url)
        self.base_url = f"{parsed.scheme}://{parsed.netloc}"
        self.domain = parsed.netloc
        self.max_pages = max_pages
        self.workers = workers

        site_name = self.domain.replace(".", "_")
        self.output_dir = Path(output_dir or f"framer_export_{site_name}")
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # the mirrored site lives under Website/; the generated docs
        # (design.md, styleguide.html) sit at the export root next to it
        self.site_dir = self.output_dir / "Website"
        self.assets_dir = self.site_dir / "assets"
        self.site_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)

        self.discovered_pages = set()
        self.downloaded_assets = {}  # remote_url -> local_path
        self.page_htmls = {}  # path -> html_content (raw, never BS4-serialized)
        self.failed_downloads = []
        self.strip_analytics = False

    def run(self):
        print(f"\n{'='*60}")
        print(f"  Framer Export")
        print(f"  {self.base_url}")
        print(f"{'='*60}\n")

        t0 = time.time()

        print("[1/6] Fetching homepage...")
        homepage_html = self._fetch_page("/")
        if not homepage_html:
            print("ERROR: Could not fetch homepage. Is the URL correct?")
            sys.exit(1)

        if "framer" not in homepage_html.lower() and "data-framer" not in homepage_html:
            print("WARNING: This may not be a Framer site. Continuing anyway...\n")

        print("[2/6] Discovering pages...")
        self._discover_pages(homepage_html)
        print(f"       Found {len(self.discovered_pages)} pages\n")

        print("[3/6] Downloading pages...")
        self._download_all_pages()
        print(f"       Downloaded {len(self.page_htmls)} pages\n")

        print("[4/6] Downloading assets (pass 1 — from HTML)...")
        self._collect_and_download_assets()
        print(f"       Downloaded {len(self.downloaded_assets)} assets")

        print("[4/6] Downloading assets (pass 2 — from JS/CSS)...")
        self._scan_downloaded_assets_for_more()
        print(f"       Total assets: {len(self.downloaded_assets)}")
        if self.failed_downloads:
            print(f"       Failed: {len(self.failed_downloads)}")
        print()

        print("[5/6] Rewriting URLs in all files...")
        self._rewrite_all_urls()
        self._rewrite_all_asset_files()

        print("[6/6] Packaging ZIP...")
        zip_path = self._create_zip()

        elapsed = time.time() - t0
        print(f"\n{'='*60}")
        print(f"  Done in {elapsed:.1f}s")
        print(f"  Pages: {len(self.page_htmls)}")
        print(f"  Assets: {len(self.downloaded_assets)}")
        print(f"  Output: {zip_path}")
        print(f"{'='*60}\n")

        return zip_path

    # ── Page Discovery ──────────────────────────────────────────

    def _fetch_page(self, path):
        url = urljoin(self.base_url, path)
        try:
            resp = SESSION.get(url, timeout=30, allow_redirects=True)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as e:
            print(f"  WARN: Failed to fetch {url}: {e}")
            return None

    def _discover_pages(self, homepage_html):
        self.discovered_pages.add("/")
        self._discover_from_sitemap()
        self._discover_from_search_index(homepage_html)
        self._discover_from_links(homepage_html, "/")

        if len(self.discovered_pages) > self.max_pages:
            print(f"  NOTE: Limiting to {self.max_pages} pages (found {len(self.discovered_pages)})")
            prioritized = sorted(self.discovered_pages, key=lambda p: (p != "/", p.count("/"), len(p)))
            self.discovered_pages = set(prioritized[:self.max_pages])

    def _discover_from_sitemap(self):
        for sitemap_path in ["/sitemap.xml", "/sitemap_index.xml"]:
            url = urljoin(self.base_url, sitemap_path)
            try:
                resp = SESSION.get(url, timeout=15)
                if resp.status_code != 200:
                    continue
                root = ET.fromstring(resp.content)
                ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
                for loc in root.findall(".//s:loc", ns):
                    parsed = urlparse(loc.text.strip())
                    if parsed.netloc == self.domain or parsed.netloc == "":
                        path = parsed.path or "/"
                        self.discovered_pages.add(path)
            except Exception:
                continue

    def _discover_from_search_index(self, html):
        match = re.search(r'name="framer-search-index"\s+content="([^"]+)"', html)
        if not match:
            match = re.search(r'content="([^"]+)"\s+name="framer-search-index"', html)
        if not match:
            return

        try:
            resp = SESSION.get(match.group(1), timeout=30)
            resp.raise_for_status()
            index = resp.json()
            for path_or_key in index:
                path = path_or_key if path_or_key.startswith("/") else f"/{path_or_key}"
                self.discovered_pages.add(path)
        except Exception as e:
            print(f"  WARN: Could not fetch search index: {e}")

    def _discover_from_links(self, html, current_path):
        for match in re.finditer(r"""<a\s[^>]*href=["']([^"']*)["']""", html):
            href = match.group(1)
            if href.startswith("#") or href.startswith("mailto:") or href.startswith("tel:"):
                continue
            if href.startswith("//"):  # protocol-relative → treat as absolute
                href = "https:" + href
            if href.startswith("http"):
                parsed = urlparse(href)
                if parsed.netloc != self.domain:
                    continue
                href = parsed.path
            elif href.startswith("./"):
                href = urljoin(current_path, href)
            elif not href.startswith("/"):
                href = urljoin(current_path + "/", href)

            href = href.rstrip("/") or "/"
            if not href.startswith("/"):
                href = "/" + href
            self.discovered_pages.add(href)

    # ── Page Downloading ────────────────────────────────────────

    def _download_all_pages(self):
        pages = sorted(self.discovered_pages)
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(self._fetch_page, p): p for p in pages}
            done = 0
            for future in as_completed(futures):
                path = futures[future]
                html = future.result()
                if html:
                    self.page_htmls[path] = html
                    self._discover_from_links(html, path)
                done += 1
                if done % 20 == 0:
                    print(f"       {done}/{len(pages)} pages fetched...")

    # ── Asset Collection & Download ─────────────────────────────

    def _collect_and_download_assets(self):
        asset_urls = set()
        for html in self.page_htmls.values():
            asset_urls.update(self._extract_all_cdn_urls(html))

        print(f"       Found {len(asset_urls)} unique assets to download")
        self._download_assets(asset_urls)

    def _extract_all_cdn_urls(self, text):
        """Extract all CDN URLs from any text (HTML, JS, CSS)."""
        urls = set()
        for match in CDN_URL_RE.finditer(text):
            raw = match.group(0)
            raw = raw.rstrip("`,;)'\"}]")
            if raw:
                urls.add(raw)
        return self._filter_downloadable(urls)

    def _filter_downloadable(self, urls):
        filtered = set()
        for u in urls:
            if not u or not u.startswith("http"):
                continue
            parsed = urlparse(u)
            if parsed.netloc in SKIP_DOMAINS:
                continue
            if self._is_downloadable(u):
                filtered.add(u)
        return filtered

    def _is_downloadable(self, url):
        parsed = urlparse(url)
        domain = parsed.netloc.lower()

        if any(cdn in domain for cdn in FRAMER_CDN_DOMAINS):
            return True

        if domain == self.domain:
            ext = Path(parsed.path.lower()).suffix
            if ext in ASSET_EXTENSIONS:
                return True

        ext = Path(parsed.path.lower()).suffix
        if ext in {".woff", ".woff2", ".ttf", ".otf", ".eot"}:
            return True

        return False

    def _download_assets(self, urls):
        new_urls = {u for u in urls if u not in self.downloaded_assets}
        if not new_urls:
            return

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(self._download_single_asset, u): u for u in new_urls}
            done = 0
            for future in as_completed(futures):
                url = futures[future]
                result = future.result()
                if result:
                    self.downloaded_assets[url] = result
                else:
                    self.failed_downloads.append(url)
                done += 1
                if done % 50 == 0:
                    print(f"       {done}/{len(new_urls)} assets downloaded...")

    def _download_single_asset(self, url, retries=2):
        for attempt in range(retries + 1):
            try:
                resp = SESSION.get(url, timeout=30, stream=True)
                resp.raise_for_status()

                local_path = self._url_to_local_path(url)
                full_path = self.assets_dir / local_path
                # defense in depth: never write outside the assets dir
                try:
                    full_path.resolve().relative_to(self.assets_dir.resolve())
                except ValueError:
                    return None
                full_path.parent.mkdir(parents=True, exist_ok=True)

                with open(full_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        f.write(chunk)

                return local_path
            except Exception:
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                return None

    def _scan_downloaded_assets_for_more(self):
        """Second pass: scan downloaded JS/CSS/MJS files for more CDN URLs
        AND resolve relative dynamic imports in MJS files."""
        extra_urls = set()
        for local_path in list(self.downloaded_assets.values()):
            ext = Path(local_path).suffix.lower()
            if ext not in TEXT_ASSET_EXTENSIONS:
                continue
            full_path = self.assets_dir / local_path
            try:
                content = full_path.read_text(encoding="utf-8", errors="replace")
                extra_urls.update(self._extract_all_cdn_urls(content))
            except Exception:
                continue

        new_urls = extra_urls - set(self.downloaded_assets.keys())
        if new_urls:
            print(f"       Found {len(new_urls)} additional assets in JS/CSS")
            self._download_assets(new_urls)

        self._resolve_dynamic_imports()

    def _resolve_dynamic_imports(self):
        """Third pass: find relative dynamic imports like import("./file.mjs")
        in MJS/JS files, resolve their full CDN URLs, and download them."""
        dynamic_re = re.compile(r'import\(["`](\./[^"`]+)["`]\)')
        rounds = 0
        while rounds < 5:
            rounds += 1
            new_urls = set()
            for remote_url, local_path in list(self.downloaded_assets.items()):
                ext = Path(local_path).suffix.lower()
                if ext not in {".mjs", ".js"}:
                    continue
                full_path = self.assets_dir / local_path
                if not full_path.exists():
                    continue
                try:
                    content = full_path.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                base_url = remote_url.rsplit("/", 1)[0] + "/"
                for m in dynamic_re.finditer(content):
                    rel = m.group(1)
                    if rel.startswith("./"):
                        rel = rel[2:]
                    abs_url = base_url + rel
                    if abs_url.startswith("https://framer.com/"):
                        continue
                    if abs_url not in self.downloaded_assets:
                        new_urls.add(abs_url)

            new_urls -= set(self.downloaded_assets.keys())
            if not new_urls:
                break
            print(f"       Found {len(new_urls)} dynamically-imported modules (round {rounds})")
            self._download_assets(new_urls)

    def _url_to_local_path(self, url):
        parsed = urlparse(url)
        domain = (parsed.netloc.replace(":", "_").replace("/", "_").replace("\\", "_")) or "site"
        if domain in (".", ".."):
            domain = "site"
        path = parsed.path.lstrip("/")

        if not path:
            path = "index"

        ext = Path(path).suffix.lower()
        if not ext or ext not in ASSET_EXTENSIONS:
            content_hint = ""
            if "image" in url.lower() or "/images/" in url:
                content_hint = ".png"
            elif ".mjs" in url or "script" in url.lower():
                content_hint = ".mjs"
            if content_hint:
                path += content_hint

        if parsed.query:
            query_hash = hashlib.md5(parsed.query.encode()).hexdigest()[:8]
            stem = Path(path).stem
            ext = Path(path).suffix
            path = str(Path(path).parent / f"{stem}_{query_hash}{ext}")

        # sanitize against path traversal when mirroring arbitrary sites
        safe_segments = [s for s in re.split(r"[\\/]+", path) if s not in ("", ".", "..")]
        if not safe_segments:
            safe_segments = ["index"]
        return os.path.join(domain, *safe_segments)

    # ── URL Rewriting ───────────────────────────────────────────

    def _build_replacement_map(self):
        """Build sorted list of (remote_url, local_path) longest-first."""
        items = sorted(self.downloaded_assets.items(), key=lambda x: len(x[0]), reverse=True)
        return items

    def _rewrite_all_urls(self):
        """Rewrite URLs in HTML pages using pure string replacement (no BS4 serialization)."""
        replacements = self._build_replacement_map()

        for path, html in self.page_htmls.items():
            if path == "/":
                page_depth = 0
            else:
                page_depth = path.strip("/").count("/") + 1

            prefix = "../" * page_depth if page_depth > 0 else "./"

            rewritten = self._rewrite_text(html, replacements, f"{prefix}assets/")
            rewritten = self._rewrite_internal_links_regex(rewritten, path)

            if self.strip_analytics:
                rewritten = self._strip_analytics_regex(rewritten)

            self._save_page(path, rewritten)

    def _rewrite_all_asset_files(self):
        """Rewrite URLs inside downloaded CSS, JS, MJS, SVG files.

        CSS files: use relative paths (CSS url() resolves from the CSS file location).
        JS/MJS files: use root-relative /assets/ paths (JS sets src on DOM elements,
        which the browser resolves from the page URL, not the module URL).
        """
        replacements = self._build_replacement_map()

        for remote_url, local_path in list(self.downloaded_assets.items()):
            ext = Path(local_path).suffix.lower()
            if ext not in TEXT_ASSET_EXTENSIONS:
                continue

            full_path = self.assets_dir / local_path
            if not full_path.exists():
                continue

            try:
                content = full_path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue

            use_root_relative = ext in {".js", ".mjs", ".json"}
            asset_dir = str(full_path.parent)

            new_content = content
            for r_url, l_path in replacements:
                if r_url not in new_content:
                    continue
                if use_root_relative:
                    new_content = new_content.replace(r_url, f"/assets/{l_path}")
                else:
                    target_path = str(self.assets_dir / l_path)
                    rel_path = os.path.relpath(target_path, asset_dir)
                    new_content = new_content.replace(r_url, rel_path)

            for r_url, l_path in replacements:
                escaped = r_url.replace("&", "&amp;")
                if escaped != r_url and escaped in new_content:
                    if use_root_relative:
                        new_content = new_content.replace(escaped, f"/assets/{l_path}")
                    else:
                        target_path = str(self.assets_dir / l_path)
                        rel_path = os.path.relpath(target_path, asset_dir)
                        new_content = new_content.replace(escaped, rel_path)

            if new_content != content:
                full_path.write_text(new_content, encoding="utf-8")

    def _rewrite_text(self, text, replacements, asset_prefix):
        """Replace all remote URLs with local paths in any text."""
        for remote_url, local_path in replacements:
            ref = f"{asset_prefix}{local_path}"
            text = text.replace(remote_url, ref)

            escaped = remote_url.replace("&", "&amp;")
            if escaped != remote_url:
                text = text.replace(escaped, ref)

        return text

    def _rewrite_internal_links_regex(self, html, current_path):
        """Rewrite <a href> links to work with directory-based page layout.

        Pages are stored as dir/index.html (e.g., contact/index.html).
        Links are rewritten as relative directory paths so that:
        - React Router can still intercept and animate transitions
        - Static fallback works (browser resolves to dir/index.html)
        """
        if current_path == "/":
            page_depth = 0
        else:
            page_depth = current_path.strip("/").count("/") + 1

        def replace_a_href(match):
            before = match.group(1)
            quote = match.group(2)
            href = match.group(3)

            if href.startswith("//"):  # protocol-relative → absolute
                href = "https:" + href

            if href.startswith("http"):
                parsed = urlparse(href)
                if parsed.netloc != self.domain:
                    return match.group(0)
                target = parsed.path or "/"
            elif href.startswith("#") or href.startswith("mailto:") or href.startswith("tel:") or href.startswith("javascript:"):
                return match.group(0)
            elif href.startswith("/"):
                target = href
            elif href.startswith("./assets/") or href.startswith("../assets/"):
                return match.group(0)
            elif href.startswith("./"):
                target = urljoin(current_path, href)
            else:
                return match.group(0)

            frag = ""
            if "#" in target:
                target, frag = target.split("#", 1)
                frag = "#" + frag
            if "?" in target:
                target = target.split("?")[0]
            target = target.rstrip("/") or "/"

            prefix = "../" * page_depth if page_depth > 0 else "./"
            if target == "/":
                new_href = f"{prefix}" if page_depth > 0 else "./"
            else:
                new_href = f"{prefix}{target.strip('/')}"

            return f'{before}href={quote}{new_href}{frag}{quote}'

        return re.sub(r'''(<a\s[^>]*?)href=(["'])([^"']*)\2''', replace_a_href, html, flags=re.IGNORECASE)

    def _strip_analytics_regex(self, html):
        """Remove tracking scripts using regex (preserves original HTML encoding)."""
        tracking = [
            r'<script[^>]*src="[^"]*(?:googletagmanager|google-analytics|sentry-cdn|debugbear|posthog|events\.framer\.com|hotjar)[^"]*"[^>]*>.*?</script>',
            r'<script[^>]*src="[^"]*(?:googletagmanager|google-analytics|sentry-cdn|debugbear|posthog|events\.framer\.com|hotjar)[^"]*"[^>]*/?>',
            r'<script[^>]*>(?:[^<]|<(?!/script))*(?:googletagmanager|google-analytics|gtag|fbevents|posthog)(?:[^<]|<(?!/script))*</script>',
            r'<noscript>(?:[^<]|<(?!/noscript))*(?:googletagmanager)(?:[^<]|<(?!/noscript))*</noscript>',
        ]
        for pattern in tracking:
            html = re.sub(pattern, '', html, flags=re.DOTALL | re.IGNORECASE)
        return html

    def _save_page(self, path, html):
        if path == "/":
            filepath = self.site_dir / "index.html"
        else:
            clean = path.strip("/")
            filepath = self.site_dir / clean / "index.html"

        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(html, encoding="utf-8")

    # ── ZIP Packaging ───────────────────────────────────────────

    def _create_zip(self):
        # namespace by the per-job output dir name so concurrent exports of the
        # same domain never clobber each other's archive
        zip_name = f"{self.output_dir.name}__{self.domain.replace('.', '_')}.zip"
        zip_path = self.output_dir.parent / zip_name

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(self.output_dir):
                for f in files:
                    full = Path(root) / f
                    arcname = full.relative_to(self.output_dir)
                    zf.write(full, arcname)

        return zip_path


def main():
    parser = argparse.ArgumentParser(
        description="Export a Framer site to self-hosted HTML, CSS, and JS."
    )
    parser.add_argument("url", help="URL of the Framer site to export")
    parser.add_argument("--max-pages", type=int, default=300, help="Max pages to download (default: 300)")
    parser.add_argument("--workers", type=int, default=10, help="Parallel download workers (default: 10)")
    parser.add_argument("--output", "-o", help="Output directory name")
    parser.add_argument("--single", action="store_true", help="Export only the homepage")
    parser.add_argument("--strip-analytics", action="store_true", help="Remove tracking scripts (GTM, etc.)")
    args = parser.parse_args()

    url = args.url
    if not url.startswith("http"):
        url = f"https://{url}"

    max_pages = 1 if args.single else args.max_pages

    exporter = FramerExporter(
        url=url,
        output_dir=args.output,
        max_pages=max_pages,
        workers=args.workers,
    )
    if args.strip_analytics:
        exporter.strip_analytics = True
    exporter.run()


if __name__ == "__main__":
    main()
