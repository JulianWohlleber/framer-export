#!/usr/bin/env python3
"""
generic_export — mirror any website (not just Framer) to self-hosted
HTML/CSS/JS, then hand off to style_extractor for the design docs.

GenericExporter reuses FramerExporter's download / zip / page-saving
machinery but replaces the Framer-specific page discovery and asset
extraction with a generic crawler + asset rewriter that resolves
relative URLs against each page/stylesheet.
"""

import os
import re
import html as _html
from pathlib import Path
from urllib.parse import urljoin, urlparse

from framer_export import FramerExporter, ASSET_EXTENSIONS, SKIP_DOMAINS

# hosts that serve CSS/fonts without a file extension
FONT_CSS_HOSTS = ("fonts.googleapis.com", "use.typekit.net", "use.fontawesome.com", "fonts.bunny.net")

ASSET_ATTR_RE = re.compile(r'\b(src|href|poster|data-src)=["\']([^"\']+)["\']', re.I)
SRCSET_RE = re.compile(r'srcset=["\']([^"\']+)["\']', re.I)
URL_FUNC_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
CSS_IMPORT_RE = re.compile(r'@import\s+(?:url\()?\s*["\']([^"\']+)["\']', re.I)


class GenericExporter(FramerExporter):

    # ── page discovery (sitemap + same-domain link crawl) ─────
    def _discover_pages(self, homepage_html):
        self.discovered_pages.add("/")
        self._discover_from_sitemap()
        self._discover_from_links(homepage_html, "/")

        if len(self.discovered_pages) > self.max_pages:
            prioritized = sorted(
                self.discovered_pages,
                key=lambda p: (p != "/", p.count("/"), len(p)),
            )
            self.discovered_pages = set(prioritized[: self.max_pages])

    # ── same-site test ────────────────────────────────────────
    def _same_site(self, host):
        a = host.lower().split(":")[0]
        b = self.domain.lower().split(":")[0]
        a = a[4:] if a.startswith("www.") else a
        b = b[4:] if b.startswith("www.") else b
        if not a or not b:
            return a == b
        return a == b or a.endswith("." + b) or b.endswith("." + a)

    @staticmethod
    def _looks_like_media(parsed):
        blob = (parsed.path + "?" + (parsed.query or "")).lower()
        return bool(re.search(
            r"/(?:_next/image|cdn-cgi/image|images?|img|media|uploads|photos?)\b|[?&](?:url|image|src)=",
            blob,
        ))

    def _is_downloadable_generic(self, url):
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            return False
        host = p.netloc.lower().split(":")[0]
        if host in SKIP_DOMAINS:
            return False
        if any(h in host for h in FONT_CSS_HOSTS):
            return True
        ext = Path(p.path.lower()).suffix
        if self._same_site(host):
            if ext in ASSET_EXTENSIONS and ext not in (".html", ".htm"):
                return True
            # extensionless media endpoints (e.g. /_next/image?url=…) — but not pages
            if ext == "" and self._looks_like_media(p):
                path_norm = p.path.rstrip("/") or "/"
                return path_norm not in self.discovered_pages
            return False
        return ext in ASSET_EXTENSIONS

    # googleapis CSS has no extension — give it one so it gets rewritten
    def _url_to_local_path(self, url):
        lp = super()._url_to_local_path(url)
        host = urlparse(url).netloc.lower()
        if any(h in host for h in FONT_CSS_HOSTS) and not lp.lower().endswith(".css"):
            lp = lp + ".css"
        return lp

    # ── asset collection (pass 1: from HTML) ──────────────────
    def _collect_and_download_assets(self):
        urls = set()
        for path, html in self.page_htmls.items():
            page_url = urljoin(self.base_url, path)
            urls |= self._extract_assets_from_html(html, page_url)
        print(f"       Found {len(urls)} assets in HTML")
        self._download_assets(urls)

    def _extract_assets_from_html(self, html, page_url):
        raw = set()
        for m in ASSET_ATTR_RE.finditer(html):
            raw.add(m.group(2))
        for m in SRCSET_RE.finditer(html):
            for part in m.group(1).split(","):
                tok = part.strip().split(" ")[0]
                if tok:
                    raw.add(tok)
        for u in URL_FUNC_RE.findall(html):
            raw.add(u)
        return self._resolve_and_filter(raw, page_url)

    def _resolve_and_filter(self, raw_urls, base):
        out = set()
        for u in raw_urls:
            u = _html.unescape(u.strip())
            if not u or u.startswith(("data:", "#", "mailto:", "tel:", "javascript:", "blob:")):
                continue
            absu = urljoin(base, u).split("#")[0]
            if self._is_downloadable_generic(absu):
                out.add(absu)
        return out

    # ── asset collection (pass 2: from downloaded CSS) ────────
    def _scan_downloaded_assets_for_more(self):
        for _ in range(4):  # follow @import chains a few levels
            extra = set()
            for remote_url, local_path in list(self.downloaded_assets.items()):
                if Path(local_path).suffix.lower() != ".css":
                    continue
                full = self.assets_dir / local_path
                try:
                    content = full.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                raw = set(URL_FUNC_RE.findall(content)) | set(CSS_IMPORT_RE.findall(content))
                extra |= self._resolve_and_filter(raw, remote_url)
            new = extra - set(self.downloaded_assets.keys())
            if not new:
                break
            print(f"       Found {len(new)} more assets in CSS")
            self._download_assets(new)

    # ── rewriting ─────────────────────────────────────────────
    def _local_ref(self, raw, base):
        """Absolute-resolve `raw` against `base`; return local path or None."""
        absu = urljoin(base, _html.unescape(raw)).split("#")[0]
        lp = self.downloaded_assets.get(absu) or self.downloaded_assets.get(absu.split("?")[0])
        return lp

    def _rewrite_all(self, strip_analytics=False):
        for path, html in self.page_htmls.items():
            self._rewrite_page(path, html, strip_analytics)
        for remote_url, local_path in list(self.downloaded_assets.items()):
            ext = Path(local_path).suffix.lower()
            if ext == ".css":
                self._rewrite_css_file(remote_url, local_path)
            elif ext in (".js", ".mjs", ".json"):
                self._rewrite_js_file(local_path)

    def _rewrite_page(self, path, html, strip_analytics):
        page_url = urljoin(self.base_url, path)
        depth = 0 if path == "/" else path.strip("/").count("/") + 1
        prefix = "../" * depth if depth > 0 else "./"

        def to_local(raw):
            lp = self._local_ref(raw, page_url)
            return (prefix + "assets/" + lp) if lp else None

        def repl_attr(m):
            whole, val = m.group(0), m.group(2)
            lf = to_local(val)
            return whole.replace(val, lf) if lf else whole

        html = ASSET_ATTR_RE.sub(repl_attr, html)

        def repl_srcset(m):
            parts = []
            for part in m.group(1).split(","):
                seg = part.strip()
                if not seg:
                    continue
                bits = seg.split()
                lf = to_local(bits[0])
                rest = " " + " ".join(bits[1:]) if len(bits) > 1 else ""
                parts.append((lf or bits[0]) + rest)
            return 'srcset="' + ", ".join(parts) + '"'

        html = SRCSET_RE.sub(repl_srcset, html)
        html = URL_FUNC_RE.sub(
            lambda m: "url(" + (to_local(m.group(1)) or m.group(1)) + ")", html
        )

        # internal page links → directory-relative (reuse base impl)
        html = self._rewrite_internal_links_regex(html, path)
        if strip_analytics:
            html = self._strip_analytics_regex(html)
        self._save_page(path, html)

    def _rewrite_css_file(self, remote_url, local_path):
        full = self.assets_dir / local_path
        if not full.exists():
            return
        try:
            content = full.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return
        css_dir = full.parent

        def to_rel(raw):
            absu = urljoin(remote_url, raw.strip()).split("#")[0]
            lp = self.downloaded_assets.get(absu) or self.downloaded_assets.get(absu.split("?")[0])
            if not lp:
                return None
            return os.path.relpath(self.assets_dir / lp, css_dir)

        content = URL_FUNC_RE.sub(
            lambda m: "url(" + (to_rel(m.group(1)) or m.group(1)) + ")", content
        )
        content = CSS_IMPORT_RE.sub(
            lambda m: m.group(0).replace(m.group(1), to_rel(m.group(1)) or m.group(1)), content
        )
        full.write_text(content, encoding="utf-8")

    def _rewrite_js_file(self, local_path):
        full = self.assets_dir / local_path
        if not full.exists():
            return
        try:
            content = full.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return
        changed = False
        # longest URL first so a prefix URL can't corrupt a longer one
        for remote_url, lp in sorted(self.downloaded_assets.items(), key=lambda x: len(x[0]), reverse=True):
            if remote_url in content:
                content = content.replace(remote_url, "/assets/" + lp)
                changed = True
        if changed:
            full.write_text(content, encoding="utf-8")
