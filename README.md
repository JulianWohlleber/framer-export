# Framer Export

Convert any Framer site into a self-hosted HTML/CSS/JS package — ready to deploy anywhere.

Paste a URL, get a ZIP. Animations, page transitions, fonts, images — everything works offline.

## What it does

- Crawls all pages via sitemap, search index, and link discovery
- Downloads every asset from Framer's CDN (JS modules, CSS, fonts, images, videos)
- Resolves dynamically-imported ES modules (font loaders, page components, utilities)
- Rewrites all URLs to local paths so nothing depends on external servers
- Preserves Framer Motion animations, scroll effects, hover states, and page transitions
- Strips analytics/tracking scripts (optional)
- Outputs a clean ZIP you can upload to any static host

## Quick start

```bash
pip install -r requirements.txt
```

### Web UI

```bash
python3 app.py
# Open http://localhost:4242
```

### CLI

```bash
python3 framer_export.py https://yoursite.framer.website

# Options
python3 framer_export.py https://yoursite.framer.website --max-pages 50
python3 framer_export.py https://yoursite.framer.website --strip-analytics
python3 framer_export.py https://yoursite.framer.website --single  # homepage only
```

## How it works

1. **Page discovery** — Fetches sitemap.xml, the Framer search index JSON, and crawls `<a>` links
2. **Asset download (3 passes)**:
   - Pass 1: Extract CDN URLs from all HTML pages
   - Pass 2: Scan downloaded JS/CSS/MJS files for additional CDN URLs
   - Pass 3: Resolve relative `import("./...")` in ES modules (font loaders, lazy-loaded pages)
3. **URL rewriting** — Replaces all remote URLs with local paths. JS/MJS use root-relative `/assets/...` paths; CSS uses relative paths
4. **Directory layout** — Pages saved as `contact/index.html` (not `contact.html`) so React Router and static file servers both work
5. **ZIP packaging** — Everything bundled into a single deployable archive

## Deployment

Unzip and serve with any static file server:

```bash
unzip framer_export_*.zip -d site
cd site
python3 -m http.server 8080
```

Or upload to Netlify, Vercel, Cloudflare Pages, S3, or any web host.

## Requirements

- Python 3.8+
- `requests`, `beautifulsoup4`, `lxml`, `flask`
