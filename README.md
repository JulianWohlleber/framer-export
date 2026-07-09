<p align="center">
  <img src="docs/icon.png" alt="Scrape_ app icon" width="118">
</p>

<h1 align="center">Scrape_</h1>

<p align="center"><em>Mirror any website to self-hosted HTML — and get a design reference for it, automatically.</em></p>

<p align="center">
  <img src="docs/hero.png" alt="Scrape_ — any site, mirrored" width="880">
</p>

---

Paste a URL, get a ZIP. Scrape_ downloads a site's pages and every asset — CSS, JS, fonts, images, video — and rewrites the links so the whole thing runs offline on any static host. For **Framer** sites it goes further and preserves the Motion animations and page transitions.

Then it does something most mirrors don't: it reads the site's stylesheets and writes a **design reference** — a `design.md` and a live `styleguide.html` — so every export ships with a readable map of the site's colors, type, spacing and effects.

## Two modes

| Mode | For | Engine |
|---|---|---|
| **Framer sites** | `*.framer.website` + Framer custom domains | search-index & module-chain aware; preserves Framer Motion animations |
| **Other websites** | any static / server-rendered site | generic crawler + asset mirror |

## The part I'm proud of — auto design docs

Every export runs a style extractor over the downloaded CSS and produces two documents:

- **`design.md`** — the palette by **semantic role** (canvas / surface / text / accent / border) with per-color usage, design tokens, the type scale, spacing, imagery (formats, pixel dimensions, roles), components, layout and effects — each with a line of usage guidance.
- **`styleguide.html`** — a live, visual version: real swatches, font specimens rendered in the site's own fonts, and an image gallery. Framed in my [design_space](https://github.com/JulianWohlleber/CL-design-space-studio) design system.

Color detection resolves `var()` tokens, is alpha-aware (so overlays don't masquerade as brand colors), and surfaces the site's named tokens first.

## What you get

```
Website/                 the mirrored site — pages + assets
  index.html
  about/index.html
  assets/…
<name>-design.md         design reference, at the root
<name>-styleguide.html   live styleguide, at the root
```

## Quick start

```bash
pip install -r requirements.txt
python3 app.py                      # web UI → http://localhost:4242
```

Or from the CLI (Framer mode):

```bash
python3 framer_export.py https://yoursite.framer.website --single
```

## How it works

1. **Discover** — sitemap, the Framer search-index (Framer mode), and same-domain link crawling.
2. **Download (multi-pass)** — pull assets from the HTML, then scan the downloaded CSS/JS for more (`url()`, `@import`, and Framer's relative ES-module `import()` chain), fetching cross-origin fonts and CDN images too.
3. **Rewrite** — remote URLs → local paths, internal links → directory-relative, pages saved as `dir/index.html` so client routers *and* static servers both work.
4. **Extract** — parse the CSS for tokens, colors, fonts, imagery and effects; render `design.md` + `styleguide.html`.
5. **Package** — the site under `Website/`, the two docs at the root.

## An honest limitation

Static mirroring can't fully rebuild **client-rendered SPAs** — a Nuxt/Next/Vue app that fetches a runtime manifest or data from its own origin will keep its shell and styles but may not re-hydrate its content or animations. Framer and server-rendered sites reconstruct faithfully. The design reference is read from the static CSS, so it works for *any* site regardless.

*(Tested against a Nuxt site with a smooth-scroll library and video backgrounds: the header and styles came through, the JS-driven hero didn't — the failure was legible in the console, which is the point.)*

## Notes

- The web UI is styled with the linkable **design_space** system (loads from `~/design-space-studio/`, else the bundled `./design-system/`).
- Point it only at sites you have the right to copy; it fetches whatever URL you give it.
- Python 3.8+ · `requests` · `beautifulsoup4` · `lxml` · `flask`

---

<p align="center"><sub><b>d—s</b> · design_space</sub></p>
