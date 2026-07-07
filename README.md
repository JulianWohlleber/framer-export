# Framer / Web Export

Convert any website — Framer sites *or* generic sites — into a self-hosted HTML/CSS/JS package, and auto-generate a design reference for it.

Paste a URL, get a ZIP. Fonts, images, videos, and (for Framer) animations and page transitions work offline. Every export also ships a `design.md` + `styleguide.html` summarizing the site's design.

## Two modes

| Tab | For | Engine |
|-----|-----|--------|
| **Framer sites** | `*.framer.website` and Framer-hosted custom domains | `framer_export.py` — search-index + module-chain aware, preserves Framer Motion animations |
| **Other websites** | any static/SSR site | `generic_export.py` — generic crawler + asset mirror |

## Every export includes a design reference

Both modes run `style_extractor.py` over the downloaded site and add two documents to the ZIP:

- **`<name>-design.md`** — color palette with **semantic roles** (canvas / surface / text / accent / border) and per-color usage, design tokens, typography + type scale, spacing, imagery (formats, dimensions, roles), components, layout, and effects — with usage guidance.
- **`<name>-styleguide.html`** — a live, visual style reference, framed in the [design_space](https://github.com/JulianWohlleber/CL-design-space-studio) design system, with real swatches, font specimens, and an image gallery.

## ZIP structure

```
Website/                 all pages + assets
  index.html
  about/index.html
  assets/…
<name>-design.md         at the root
<name>-styleguide.html   at the root
```

## Quick start

```bash
pip install -r requirements.txt
python3 app.py          # web UI → http://localhost:4242
```

CLI (Framer mode):

```bash
python3 framer_export.py https://yoursite.framer.website
python3 framer_export.py https://yoursite.framer.website --max-pages 50 --strip-analytics
python3 framer_export.py https://yoursite.framer.website --single   # homepage only
```

## How it works

1. **Page discovery** — sitemap.xml, the Framer search-index JSON (Framer mode), and same-domain `<a>` crawling.
2. **Asset download (multi-pass)** — extract assets from HTML, then scan downloaded CSS/JS for more (`url()`, `@import`, and Framer's relative ES-module `import()` chain), fetching cross-origin assets (fonts, CDN images) for self-hosting.
3. **URL rewriting** — remote URLs → local paths; internal links → directory-relative; pages saved as `dir/index.html` so both client routers and static servers work.
4. **Style extraction** — parse CSS/HTML for tokens, colors (var-resolved, alpha-aware), fonts, imagery (with pixel dimensions), effects; render `design.md` + `styleguide.html`.
5. **ZIP** — the mirrored site under `Website/`, the two docs at the root.

## Deployment

```bash
unzip *_*.zip -d site && cd site/Website
python3 -m http.server 8080
```

Or upload the `Website/` folder to Netlify, Vercel, Cloudflare Pages, S3, or any web host.

## Limitations

Static mirroring can't fully reconstruct **client-rendered SPAs** (e.g. Nuxt/Next/Vue apps that fetch a runtime manifest or data from their own origin) — the shell and styles are captured, but JS-driven content and animations may not hydrate. Framer and SSR/static sites reconstruct faithfully. The design reference (`design.md` / `styleguide.html`) is extracted from the static CSS and works for any site.

## Design system

The web UI is styled with the linkable **design_space** system. It loads from `~/design-space-studio/` if present, otherwise from the bundled `./design-system/` copy.

## Requirements

Python 3.8+ · `requests`, `beautifulsoup4`, `lxml`, `flask`
