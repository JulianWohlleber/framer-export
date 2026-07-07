#!/usr/bin/env python3
"""
style_extractor — derive a design profile from a downloaded site and emit
two reference documents:

  <name>-design.md         a structured summary of the page's styles
  <name>-styleguide.html   a live style reference (rendered with the
                           design_space design system as its chrome)

Works on any locally-downloaded site (Framer or generic). It reads the
saved HTML + CSS, extracts colors, typography, spacing, radii, shadows,
breakpoints and CSS custom properties, and renders both documents into the
export directory so they ride along in the ZIP.

Style analysis only — it summarises tokens, never reproduces page copy.
"""

import colorsys
import html as _html
import os
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

DS_CSS = "https://cdn.jsdelivr.net/gh/JulianWohlleber/CL-design-space-studio@main/design-system.css"
DS_JS = "https://cdn.jsdelivr.net/gh/JulianWohlleber/CL-design-space-studio@main/design-system.js"

MAX_CSS_BYTES = 6_000_000  # safety cap across all CSS

HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b")
RGB_RE = re.compile(r"rgba?\(\s*([0-9.]+)\s*[, ]\s*([0-9.]+)\s*[, ]\s*([0-9.]+)\s*(?:[,/]\s*([0-9.%]+)\s*)?\)", re.I)
HSL_RE = re.compile(r"hsla?\(\s*([0-9.]+)\s*[, ]\s*([0-9.]+)%\s*[, ]\s*([0-9.]+)%\s*(?:[,/]\s*([0-9.%]+)\s*)?\)", re.I)
VAR_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;}{]+)")
FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
FONT_SIZE_RE = re.compile(r"font-size\s*:\s*([0-9.]+)(px|rem|em)\b", re.I)
FONT_WEIGHT_RE = re.compile(r"font-weight\s*:\s*(\d{3}|bold|normal)\b", re.I)
RADIUS_RE = re.compile(r"border-radius\s*:\s*([^;}{]+)", re.I)
SHADOW_RE = re.compile(r"box-shadow\s*:\s*([^;}{]+)", re.I)
SPACING_RE = re.compile(r"(?:margin|padding|gap|row-gap|column-gap)[^:;{}]*:\s*([^;}{]+)", re.I)
LEN_TOKEN_RE = re.compile(r"(-?[0-9.]+)(px|rem|em)\b")
MEDIA_RE = re.compile(r"@media[^{]*?(min-width|max-width)\s*:\s*([0-9.]+)(px|rem|em)", re.I)
FONTFACE_RE = re.compile(r"@font-face\s*\{([^}]*)\}", re.I | re.S)
URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
HEADING_RULE_RE = re.compile(r"(?<![\w\-.#])(h[1-6])\b[^{}]*\{([^}]*)\}", re.I | re.S)
BODY_RULE_RE = re.compile(r"(?<![\w\-.#])(body|p)\b[^{}]*\{([^}]*)\}", re.I | re.S)
GOOGLE_FONTS_RE = re.compile(r'<link[^>]+href=["\']([^"\']*fonts\.googleapis\.com[^"\']*)["\'][^>]*>', re.I)


# ── color helpers ────────────────────────────────────────────
def _clamp(v, lo=0, hi=255):
    return max(lo, min(hi, v))


def _norm_hex(h):
    h = h.lstrip("#").lower()
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    if len(h) == 8:
        h = h[:6]  # drop alpha for grouping
    if len(h) != 6:
        return None
    return "#" + h


def _rgb_to_hex(r, g, b):
    return "#%02x%02x%02x" % (_clamp(int(round(r))), _clamp(int(round(g))), _clamp(int(round(b))))


def _hsl_to_hex(h, s, l):
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, l / 100.0, s / 100.0)
    return _rgb_to_hex(r * 255, g * 255, b * 255)


def _luminance(hexc):
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _text_on(hexc):
    return "#0b0b0b" if _luminance(hexc) > 0.45 else "#e8e5de"


def _all_colors(text):
    """Return list of normalized hex colors found in text (with repetition)."""
    out = []
    for m in HEX_RE.findall(text):
        n = _norm_hex(m)
        if n:
            out.append(n)
    for m in RGB_RE.finditer(text):
        try:
            out.append(_rgb_to_hex(float(m.group(1)), float(m.group(2)), float(m.group(3))))
        except ValueError:
            pass
    for m in HSL_RE.finditer(text):
        try:
            out.append(_hsl_to_hex(float(m.group(1)), float(m.group(2)), float(m.group(3))))
        except ValueError:
            pass
    return out


def _parse_alpha(a):
    if not a:
        return 1.0
    a = a.strip()
    try:
        return float(a[:-1]) / 100 if a.endswith("%") else float(a)
    except ValueError:
        return 1.0


def _iter_colors(text):
    """Yield (hex, alpha) for every color literal in text."""
    for m in HEX_RE.findall(text):
        n = _norm_hex(m)
        if not n:
            continue
        h = m.lstrip("#")
        alpha = 1.0
        if len(h) in (4, 8):
            hh = "".join(c * 2 for c in h) if len(h) == 4 else h
            try:
                alpha = int(hh[6:8], 16) / 255
            except ValueError:
                alpha = 1.0
        yield n, alpha
    for m in RGB_RE.finditer(text):
        try:
            yield _rgb_to_hex(float(m.group(1)), float(m.group(2)), float(m.group(3))), _parse_alpha(m.group(4))
        except ValueError:
            pass
    for m in HSL_RE.finditer(text):
        try:
            yield _hsl_to_hex(float(m.group(1)), float(m.group(2)), float(m.group(3))), _parse_alpha(m.group(4))
        except ValueError:
            pass


def _css_font_name(fam):
    """Whitelist a font-family for safe use inside a CSS context (anti-XSS)."""
    return re.sub(r"[^A-Za-z0-9 _-]", "", fam or "")[:64].strip() or "sans-serif"


def _css_safe(v):
    """Sanitize an arbitrary CSS value for use inside an inline style (anti-injection)."""
    v = str(v).split(";")[0]                 # no extra declarations
    v = re.sub(r"(?i)url\s*\(", "(", v)      # neutralize url()
    v = re.sub(r'[<>"\\{}]', "", v)
    return v.strip()[:120]


# ── length helpers ───────────────────────────────────────────
def _to_px(value, unit):
    try:
        v = float(value)
    except ValueError:
        return None
    if unit == "px":
        return v
    return v * 16.0  # rem/em → assume 16px root


# ── gather sources ───────────────────────────────────────────
def _strip_quotes(s):
    return s.strip().strip('"').strip("'").strip()


GENERIC_FAMILIES = {
    "inherit", "initial", "unset", "none", "sans-serif", "serif", "monospace",
    "system-ui", "-apple-system", "blinkmacsystemfont", "ui-sans-serif",
    "ui-monospace", "ui-serif", "cursive", "fantasy", "emoji", "math",
}


def _clean_family(raw):
    """Normalize a single font-family token; return None for junk/generics."""
    fam = _strip_quotes(_html.unescape(raw or ""))
    fam = fam.strip().strip(",").strip()
    if not fam or len(fam) < 2 or not re.search(r"[A-Za-z]", fam):
        return None
    low = fam.lower()
    if low in GENERIC_FAMILIES or low.startswith("var(") or low.startswith("-apple") \
            or low.startswith("blinkmac") or low.endswith("placeholder"):
        return None
    return fam


def _first_family(decl):
    return _clean_family(decl.split(",")[0])


def _read_sources(output_dir):
    """Collect (origin_path, css_text) tuples and the homepage HTML."""
    output_dir = Path(output_dir)
    css_sources = []
    total = 0

    # homepage html (prefer root index.html)
    home_html = ""
    home_path = output_dir / "index.html"
    if home_path.exists():
        home_html = home_path.read_text(encoding="utf-8", errors="replace")

    # inline <style> + style="" from homepage
    if home_html:
        for block in re.findall(r"<style[^>]*>(.*?)</style>", home_html, re.S | re.I):
            css_sources.append((home_path, block))
            total += len(block)
        inline = " ".join(re.findall(r'style="([^"]*)"', home_html))
        if inline:
            css_sources.append((home_path, inline))

    # all .css files in the export
    for css_file in sorted(output_dir.rglob("*.css")):
        if total > MAX_CSS_BYTES:
            break
        try:
            t = css_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        css_sources.append((css_file, t))
        total += len(t)

    return home_html, css_sources, output_dir


# ── font-face synthesis (for accurate specimens) ─────────────
def _extract_font_faces(css_sources, output_dir):
    faces = []
    seen = set()
    for origin, text in css_sources:
        for block in FONTFACE_RE.findall(text):
            fam_m = FONT_FAMILY_RE.search(block)
            if not fam_m:
                continue
            family = _first_family(fam_m.group(1))
            if not family:
                continue
            wt_m = FONT_WEIGHT_RE.search(block)
            weight = wt_m.group(1) if wt_m else "400"
            style = "italic" if re.search(r"font-style\s*:\s*italic", block, re.I) else "normal"
            # pick a usable src (prefer woff2)
            src = None
            urls = URL_RE.findall(block)
            for u in urls:
                if u.lower().split("?")[0].endswith((".woff2", ".woff", ".ttf", ".otf")):
                    src = u
                    break
            if not src and urls:
                src = urls[0]
            if not src:
                continue
            resolved = _resolve_src(src, origin, output_dir)
            if not resolved:
                continue
            key = (family.lower(), weight, style, resolved)
            if key in seen:
                continue
            seen.add(key)
            faces.append({"family": family, "weight": weight, "style": style, "src": resolved})
    return faces


def _resolve_src(src, origin, output_dir):
    src = src.strip()
    if src.startswith("data:"):
        return None
    if src.startswith("http://") or src.startswith("https://"):
        return src
    if src.startswith("/"):  # root-relative → relative to the site root
        return src.lstrip("/")
    if isinstance(origin, Path) and origin.suffix == ".css":
        try:
            target = (origin.parent / src).resolve()
            rel = target.relative_to(Path(output_dir).resolve())
            return rel.as_posix()
        except Exception:
            return None
    # came from inline html (origin = index.html at root)
    return src.lstrip("/")


# ── main extraction ──────────────────────────────────────────
# ── imagery ──────────────────────────────────────────────────
IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico"}


def _jpeg_size(path):
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return None, None
            while True:
                b = f.read(1)
                if not b:
                    break
                if b != b"\xff":
                    continue
                marker = f.read(1)
                while marker == b"\xff":
                    marker = f.read(1)
                if marker in (b"\xc0", b"\xc1", b"\xc2", b"\xc3", b"\xc5", b"\xc6",
                              b"\xc7", b"\xc9", b"\xca", b"\xcb", b"\xcd", b"\xce", b"\xcf"):
                    f.read(3)
                    h = int.from_bytes(f.read(2), "big")
                    w = int.from_bytes(f.read(2), "big")
                    return w, h
                size = int.from_bytes(f.read(2), "big")
                if size < 2:
                    break
                f.seek(size - 2, 1)
    except Exception:
        pass
    return None, None


def _image_size(path):
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if ext == ".svg":
            txt = path.read_text(encoding="utf-8", errors="replace")[:4000]
            m = re.search(r'<svg[^>]*\bviewBox=["\']\s*-?[\d.]+[ ,]+-?[\d.]+[ ,]+([\d.]+)[ ,]+([\d.]+)', txt, re.I)
            if m:
                return int(float(m.group(1))), int(float(m.group(2)))
            # width/height only when they carry no unit (or explicit px) — skip %/em/etc.
            w = re.search(r'<svg[^>]*\bwidth=["\']([\d.]+)(px)?["\']', txt, re.I)
            h = re.search(r'<svg[^>]*\bheight=["\']([\d.]+)(px)?["\']', txt, re.I)
            if w and h:
                return int(float(w.group(1))), int(float(h.group(1)))
            return None, None
        with open(path, "rb") as f:
            head = f.read(64)
        if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
            return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        if head[:6] in (b"GIF87a", b"GIF89a") and len(head) >= 10:
            return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP" and len(head) >= 30:
            fmt = head[12:16]
            if fmt == b"VP8X":
                return (int.from_bytes(head[24:27], "little") + 1,
                        int.from_bytes(head[27:30], "little") + 1)
            if fmt == b"VP8 ":
                return (int.from_bytes(head[26:28], "little") & 0x3fff,
                        int.from_bytes(head[28:30], "little") & 0x3fff)
            if fmt == b"VP8L":
                b0, b1, b2, b3 = head[21], head[22], head[23], head[24]
                return ((b1 & 0x3f) << 8 | b0) + 1, ((b3 & 0xf) << 10 | b2 << 2 | (b1 & 0xc0) >> 6) + 1
        if ext in (".jpg", ".jpeg") or head[:2] == b"\xff\xd8":
            return _jpeg_size(path)
    except Exception:
        pass
    return None, None


def _img_role(name, ext, w, h):
    n = name.lower()
    if ext == ".ico":
        return "favicon"
    if any(k in n for k in ("logo", "wordmark", "brand")):
        return "logo"
    if any(k in n for k in ("hero", "banner", "cover", "background")):
        return "hero / background"
    if any(k in n for k in ("icon", "sprite", "favicon")):
        return "icon"
    if ext == ".svg":
        return "icon" if not (w and h and max(w, h) > 256) else "illustration"
    if w and h:
        if w * h >= 600 * 400:
            return "photo / hero"
        if max(w, h) <= 96:
            return "icon"
    return "image"


def _scan_images(site_dir, docs_dir, limit=600):
    imgs = []
    for f in sorted(Path(site_dir).rglob("*")):
        if not f.is_file() or f.suffix.lower() not in IMG_EXTS:
            continue
        ext = f.suffix.lower()
        try:
            size = f.stat().st_size
        except OSError:
            size = 0
        w, h = _image_size(f)
        rel = os.path.relpath(f, docs_dir).replace(os.sep, "/")
        imgs.append({
            "name": f.name, "ext": ext.lstrip("."), "bytes": size,
            "w": w, "h": h, "role": _img_role(f.name, ext, w, h), "rel": rel,
        })
        if len(imgs) >= limit:
            break
    return imgs


# ── color usage / roles ──────────────────────────────────────
def _is_neutral(hexc):
    h = hexc.lstrip("#")
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return True
    return (max(r, g, b) - min(r, g, b)) <= 18


def _color_contexts(all_css, var_map):
    """hex -> Counter of usage context (text / background / border / icon / shadow / overlay)."""
    ctx = {}

    def colors_in(value):
        cols = list(_iter_colors(value))
        if not cols:
            r = _resolve_color_value(value, var_map)
            if r:
                cols = [(r, 1.0)]
        return cols

    def add(values, label):
        for val in values:
            is_grad = "gradient(" in val.lower()
            for hexc, alpha in colors_in(val):
                if is_grad:
                    key = "gradient"
                elif alpha < 0.85:
                    key = "overlay"
                else:
                    key = label
                ctx.setdefault(hexc, Counter())[key] += 1

    add(re.findall(r"(?<![-\w])color\s*:\s*([^;}{]+)", all_css, re.I), "text")
    add(re.findall(r"background(?:-color)?\s*:\s*([^;}{]+)", all_css, re.I), "background")
    add(re.findall(r"border(?:-[a-z]+)?(?:-color)?\s*:\s*([^;}{]+)", all_css, re.I), "border")
    add(re.findall(r"(?:fill|stroke)\s*:\s*([^;}{]+)", all_css, re.I), "icon")
    add(re.findall(r"box-shadow\s*:\s*([^;}{]+)", all_css, re.I), "shadow")
    return ctx


# ── effects / layout ─────────────────────────────────────────
def _extract_gradients(all_css):
    out, seen = [], set()
    for m in re.finditer(r"(?:linear|radial|conic)-gradient\([^;{}()]*(?:\([^()]*\)[^;{}()]*)*\)", all_css, re.I):
        g = _css_safe(m.group(0))
        if g and g not in seen:
            seen.add(g)
            out.append(g)
        if len(out) >= 6:
            break
    return out


def _extract_containers(all_css):
    c = Counter()
    for val, unit in re.findall(r"max-width\s*:\s*([0-9.]+)(px|rem)", all_css, re.I):
        px = _to_px(val, unit)
        if px and px >= 480:
            c[round(px)] += 1
    return [w for w, _ in c.most_common(5)]


def _extract_effects(all_css):
    return {
        "gradients": _extract_gradients(all_css),
        "transitions": len(re.findall(r"(?<![-\w])transition\s*:", all_css, re.I)),
        "keyframes": sorted(set(re.findall(r"@keyframes\s+([\w-]+)", all_css, re.I)))[:12],
        "backdrop": bool(re.search(r"backdrop-filter\s*:", all_css, re.I)),
        "transforms": len(re.findall(r"(?<![-\w])transform\s*:", all_css, re.I)),
    }


def _extract_buttons(all_css, var_map):
    rule = re.compile(r"([^{}]*(?:\.btn|button|\[type=[\"']?(?:submit|button))[^{}]*)\{([^}]*)\}", re.I)
    out = []
    seen = set()
    for sel, body in rule.findall(all_css):
        bg = _resolve_color_value(_grab(body, "background(?:-color)?"), var_map) if _grab(body, "background(?:-color)?") else None
        fg = _resolve_color_value(_grab(body, "color"), var_map) if _grab(body, "color") else None
        rad = _grab(body, "border-radius")
        pad = _grab(body, "padding")
        if not (bg or fg or rad or pad):
            continue
        key = (bg, fg, rad, pad)
        if key in seen:
            continue
        seen.add(key)
        out.append({"selector": _css_safe(sel.strip())[:48], "bg": bg, "fg": fg,
                    "radius": _css_safe(rad) if rad else None, "padding": _css_safe(pad) if pad else None})
        if len(out) >= 4:
            break
    return out


def _grab(body, prop):
    m = re.search(r"(?<![-\w])" + prop + r"\s*:\s*([^;}{]+)", body, re.I)
    return m.group(1).strip() if m else None


def extract_profile(site_dir, base_url, pages_count=None, docs_dir=None):
    site_dir = Path(site_dir)
    docs_dir = Path(docs_dir) if docs_dir else site_dir
    home_html, css_sources, output_dir = _read_sources(site_dir)
    all_css = "\n".join(t for _, t in css_sources)

    # CSS custom properties (strongest signal)
    css_vars = []
    var_map = {}
    seen_var = set()
    for name, value in VAR_RE.findall(all_css):
        value = value.strip()
        if not value:
            continue
        if name not in var_map:
            var_map[name] = value
        if name in seen_var:
            continue
        seen_var.add(name)
        kind = _classify_var(value)
        css_vars.append({"name": name, "value": value[:80], "kind": kind})

    # palette — rank by colors used in design-relevant properties (not
    # shadows/overlays), surfacing var()-defined color tokens first, and
    # keep alpha so translucent overlays don't masquerade as solid colors
    design_color_vals = " ".join(re.findall(
        r"(?<![-\w])(?:color|background-color|background|border-color|border|fill|stroke|outline-color|outline)\s*:\s*([^;}{]+)",
        all_css, re.I))
    pal = Counter()
    for hexc, alpha in _iter_colors(design_color_vals):
        if alpha >= 0.85:
            pal[hexc] += 1
    var_color_hexes = []
    for v in css_vars:
        if v["kind"] == "color":
            hexc = _resolve_color_value(v["value"], var_map)
            if hexc and hexc not in var_color_hexes:
                var_color_hexes.append(hexc)
    colors = []
    seen_c = set()
    for hexc in var_color_hexes:
        colors.append({"hex": hexc, "count": pal.get(hexc, 0), "token": True})
        seen_c.add(hexc)
    for hexc, c in pal.most_common():
        if hexc in seen_c:
            continue
        colors.append({"hex": hexc, "count": c, "token": False})
        seen_c.add(hexc)
        if len(colors) >= 18:
            break
    colors = colors[:18]

    # primary background / text — prefer body/html rules, fall back to frequency
    primary_bg = primary_text = None
    for block in re.findall(r"(?<![-\w])(?:body|html)\b[^{}]*\{([^}]*)\}", all_css, re.I | re.S):
        if primary_bg is None:
            bm = re.search(r"background(?:-color)?\s*:\s*([^;}{]+)", block, re.I)
            if bm:
                primary_bg = _resolve_color_value(bm.group(1), var_map)
        if primary_text is None:
            cm = re.search(r"(?<![-\w])color\s*:\s*([^;}{]+)", block, re.I)
            if cm:
                primary_text = _resolve_color_value(cm.group(1), var_map)
    bg_text = " ".join(re.findall(r"background(?:-color)?\s*:\s*([^;}{]+)", all_css, re.I))
    text_text = " ".join(re.findall(r"(?<![-\w])color\s*:\s*([^;}{]+)", all_css, re.I))
    if primary_bg is None:
        bg_colors = Counter(_all_colors(bg_text))
        primary_bg = bg_colors.most_common(1)[0][0] if bg_colors else None
    if primary_text is None:
        text_colors = Counter(_all_colors(text_text))
        primary_text = text_colors.most_common(1)[0][0] if text_colors else None

    # fonts
    fam_counts = Counter()
    for decl in FONT_FAMILY_RE.findall(all_css):
        fam = _first_family(decl)
        if fam:
            fam_counts[fam] += 1
    heading_fams, body_fams = set(), set()
    for _, body in HEADING_RULE_RE.findall(all_css):
        for decl in FONT_FAMILY_RE.findall(body):
            f = _first_family(decl)
            if f:
                heading_fams.add(f)
    for _, body in BODY_RULE_RE.findall(all_css):
        for decl in FONT_FAMILY_RE.findall(body):
            f = _first_family(decl)
            if f:
                body_fams.add(f)
    fonts_all = []
    for idx, (fam, cnt) in enumerate(fam_counts.most_common(10)):
        roles = []
        if fam in heading_fams:
            roles.append("display")
        if fam in body_fams:
            roles.append("body")
        if not roles:  # no bare-element signal → infer from frequency rank
            if idx == 0:
                roles = ["body"]
            elif idx == 1:
                roles = ["display"]
        fonts_all.append({"family": fam, "count": cnt, "role": ", ".join(roles) or "—"})
    google = []
    for href in GOOGLE_FONTS_RE.findall(home_html):
        google.append(href)
    faces = _extract_font_faces(css_sources, output_dir)

    # type scale — curate: top sizes by frequency, then collapse near-adjacent (≤1px)
    size_counts = Counter()
    for val, unit in FONT_SIZE_RE.findall(all_css):
        px = _to_px(val, unit)
        if px and 6 <= px <= 200:
            size_counts[round(px)] += 1
    top_px = sorted(px for px, _ in size_counts.most_common(12))
    collapsed = []
    for px in top_px:
        if collapsed and px - collapsed[-1] <= 1:
            if size_counts[px] > size_counts[collapsed[-1]]:
                collapsed[-1] = px
            continue
        collapsed.append(px)
    type_scale = [{"px": px, "count": size_counts[px]} for px in collapsed]

    # weights
    weights = sorted({w for w in FONT_WEIGHT_RE.findall(all_css) if w.isdigit()}, key=int)

    # spacing
    space_counts = Counter()
    for decl in SPACING_RE.findall(all_css):
        for val, unit in LEN_TOKEN_RE.findall(decl):
            px = _to_px(val, unit)
            if px and 0 < px <= 240:
                space_counts[round(px)] += 1
    spacing = [{"px": px, "count": c} for px, c in space_counts.most_common(12)]
    spacing.sort(key=lambda s: s["px"])

    # radius
    radius = []
    seen_r = set()
    for decl in RADIUS_RE.findall(all_css):
        v = decl.strip()[:40]
        if v and v not in seen_r and "var(" not in v:
            seen_r.add(v)
            radius.append(v)
        if len(radius) >= 8:
            break

    # shadows
    shadows = []
    seen_s = set()
    for decl in SHADOW_RE.findall(all_css):
        v = decl.strip()[:120]
        if v and v.lower() != "none" and v not in seen_s:
            seen_s.add(v)
            shadows.append(v)
        if len(shadows) >= 6:
            break

    # breakpoints
    bps = set()
    for _, val, unit in MEDIA_RE.findall(all_css):
        px = _to_px(val, unit)
        if px:
            bps.add(round(px))
    breakpoints = sorted(bps)

    # ── color usage + semantic roles ─────────────────────────
    color_ctx = _color_contexts(all_css, var_map)
    buttons = _extract_buttons(all_css, var_map)

    _USAGE = {"text": "text", "background": "background", "border": "border/line",
              "icon": "icon", "shadow": "shadow", "overlay": "overlay", "gradient": "gradient"}

    def _usage_of(hexc):
        c = color_ctx.get(hexc)
        return ", ".join(_USAGE.get(k, k) for k, _ in c.most_common(3)) if c else "—"

    for col in colors:
        col["usage"] = _usage_of(col["hex"])

    # accent: named token → single flat button background → first non-neutral palette color
    accent = None
    for v in css_vars:
        if v["kind"] == "color" and re.search(r"accent|primary|brand|cta|action|link", v["name"], re.I):
            accent = _resolve_color_value(v["value"], var_map)
            if accent:
                break
    if not accent:
        for b in buttons:
            if b.get("bg") and not _is_neutral(b["bg"]) and b["bg"] not in (primary_bg, primary_text):
                accent = b["bg"]
                break
    if not accent:
        for col in colors:
            if not _is_neutral(col["hex"]) and col["hex"] not in (primary_bg, primary_text):
                accent = col["hex"]
                break

    def _top_ctx(label, exclude=None, near=None):
        """Most-used flat color in `label` context; ties broken toward luminance of `near`."""
        cands = [(hexc, c.get(label, 0)) for hexc, c in color_ctx.items()
                 if c.get(label) and hexc != exclude]
        if not cands:
            return None
        top = max(c for _, c in cands)
        tied = [h for h, c in cands if c == top]
        if len(tied) == 1 or near is None:
            return tied[0]
        target = _luminance(near)
        return min(tied, key=lambda h: abs(_luminance(h) - target))

    border_color = _top_ctx("border")
    surface = _top_ctx("background", exclude=primary_bg, near=primary_bg)
    muted = _top_ctx("text", exclude=primary_text, near=primary_text)

    roles = []
    for name, hexc, note in [
        ("Canvas / background", primary_bg, "Page background"),
        ("Surface", surface, "Cards, raised panels, inputs"),
        ("Primary text", primary_text, "Body copy and headings"),
        ("Muted text", muted, "Secondary / supporting copy"),
        ("Accent", accent, "Links, buttons, highlights"),
        ("Border / line", border_color, "Dividers and outlines"),
    ]:
        if hexc:
            roles.append({"role": name, "hex": hexc, "note": note})

    # ── imagery ──────────────────────────────────────────────
    images = _scan_images(site_dir, docs_dir)
    largest = sorted([i for i in images if i["w"] and i["h"]],
                     key=lambda i: i["w"] * i["h"], reverse=True)[:6]
    imgs_html = re.findall(r"<img\b[^>]*>", home_html, re.I)
    with_alt = sum(1 for t in imgs_html if re.search(r"\balt=", t, re.I))
    alt_coverage = round(100 * with_alt / len(imgs_html)) if imgs_html else None

    # ── effects / layout ─────────────────────────────────────
    effects = _extract_effects(all_css)
    containers = _extract_containers(all_css)  # buttons extracted earlier (used for accent)

    site_prefix = os.path.relpath(site_dir, docs_dir).replace(os.sep, "/")
    if site_prefix == ".":
        site_prefix = ""

    # assets summary
    assets = _count_assets(output_dir)

    domain = urlparse(base_url).netloc or base_url
    return {
        "site": domain,
        "url": base_url,
        "pages": pages_count,
        "site_prefix": site_prefix,
        "css_vars": css_vars[:40],
        "colors": colors,
        "primary_bg": primary_bg,
        "primary_text": primary_text,
        "accent": accent,
        "roles": roles,
        "fonts_all": fonts_all,
        "google_fonts": google,
        "font_faces": faces,
        "weights": weights,
        "type_scale": type_scale,
        "spacing": spacing,
        "radius": radius,
        "shadows": shadows,
        "breakpoints": breakpoints,
        "images": images,
        "img_formats": dict(Counter(i["ext"] for i in images)),
        "img_roles": dict(Counter(i["role"] for i in images)),
        "img_total_bytes": sum(i["bytes"] for i in images),
        "largest_images": largest,
        "alt_coverage": alt_coverage,
        "effects": effects,
        "containers": containers,
        "buttons": buttons,
        "assets": assets,
        "css_files": sum(1 for _, t in css_sources),
    }


_VAR_REF_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^)]+))?\)", re.I)


def _resolve_color_value(value, var_map, depth=0):
    """Resolve a CSS value to a hex color, following var() references."""
    cols = _all_colors(value)
    if cols:
        return cols[0]
    if depth > 5:
        return None
    m = _VAR_REF_RE.search(value)
    if m:
        name, fallback = m.group(1), m.group(2)
        if name in var_map:
            r = _resolve_color_value(var_map[name], var_map, depth + 1)
            if r:
                return r
        if fallback:
            return _resolve_color_value(fallback, var_map, depth + 1)
    return None


def _classify_var(value):
    v = value.lower()
    if _all_colors(value):
        return "color"
    if "shadow" in v or re.search(r"\d+px .* rgba", v):
        return "shadow"
    if any(u in v for u in ("px", "rem", "em", "%", "vh", "vw")):
        return "size"
    if any(f in v for f in ("serif", "sans", "mono", "system", "'", '"')):
        return "font"
    if "cubic-bezier" in v or "ease" in v or "ms" in v or v.endswith("s"):
        return "motion"
    return "other"


def _count_assets(output_dir):
    out = {"css": 0, "js": 0, "img": 0, "font": 0, "media": 0, "total": 0}
    img = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico"}
    font = {".woff", ".woff2", ".ttf", ".otf", ".eot"}
    media = {".mp4", ".webm", ".ogg", ".mp3", ".wav", ".mov"}
    for f in Path(output_dir).rglob("*"):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        out["total"] += 1
        if ext == ".css":
            out["css"] += 1
        elif ext in (".js", ".mjs"):
            out["js"] += 1
        elif ext in img:
            out["img"] += 1
        elif ext in font:
            out["font"] += 1
        elif ext in media:
            out["media"] += 1
    return out


# ── page name ────────────────────────────────────────────────
def page_name_for(base_url):
    netloc = urlparse(base_url).netloc or base_url
    netloc = netloc.split(":")[0]
    if netloc.startswith("www."):
        netloc = netloc[4:]
    label = netloc.split(".")[0] if netloc else "site"
    label = re.sub(r"[^A-Za-z0-9_-]", "-", label) or "site"
    return label


# ── render: design.md ────────────────────────────────────────
def _md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def _fmt_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def render_design_md(profile):
    p = profile
    a = p["assets"]
    L = []
    L.append(f"# {p['site']} — Style Reference\n")
    L.append(f"> Auto-generated design reference for **{p['url']}**  ")
    meta = []
    if p.get("pages"):
        meta.append(f"{p['pages']} page(s)")
    meta.append(f"{a['total']} assets ({a['img']} img · {a['font']} fonts · {a['css']} css · {a['js']} js)")
    L.append("> " + " · ".join(meta) + "\n")
    L.append("A practical summary of **how this site uses style** — color, imagery, type, "
             "spacing, components and effects — written so it can guide new work in the same visual language. "
             "It describes usage patterns and tokens; it does not reproduce page content.\n")

    # ── design tokens ──
    if p["css_vars"]:
        L.append("## Design Tokens (CSS variables)\n")
        L.append("Custom properties the site exposes — the clearest signal of its design system. "
                 "Prefer these named tokens over raw values when reproducing the look.\n")
        rows = [(f"`{v['name']}`", f"`{_html.escape(v['value'])}`", v["kind"]) for v in p["css_vars"]]
        L.append(_md_table(["Token", "Value", "Kind"], rows) + "\n")

    # ── color + usage ──
    L.append("## Color\n")
    if p["roles"]:
        L.append("**Semantic roles** — the job each core color does:\n")
        rows = [(r["role"], f"`{r['hex']}`", r["note"]) for r in p["roles"]]
        L.append(_md_table(["Role", "Value", "Use it for"], rows) + "\n")
    if p["colors"]:
        L.append("**Palette & usage** — where each color actually appears (var-defined tokens first):\n")
        rows = [(f"`{c['hex']}`", "token" if c.get("token") else "—", c.get("usage", "—"), c["count"])
                for c in p["colors"]]
        L.append(_md_table(["Color", "Token", "Used as", "Uses"], rows) + "\n")
        role_set = {r["role"] for r in p["roles"]}
        tips = []
        if p["primary_bg"]:
            tips.append("use the canvas color for page backgrounds")
        if p["primary_text"]:
            tips.append("the primary-text color for copy")
        if p["accent"]:
            tips.append("reserve the accent for interaction and emphasis (links, buttons, highlights) rather than large fills")
        if "Border / line" in role_set:
            tips.append("keep borders to the dedicated line color")
        if tips:
            L.append("**How to apply:** " + "; ".join(tips) + ".\n")
    else:
        L.append("_No static colors detected (styles may be JS-rendered)._\n")

    # ── imagery ──
    imgs = p["images"]
    L.append("## Imagery\n")
    if imgs:
        fmt = " · ".join(f"{n} {ext.upper()}" for ext, n in sorted(p["img_formats"].items(), key=lambda x: -x[1]))
        rolesum = " · ".join(f"{n} {role}" for role, n in sorted(p["img_roles"].items(), key=lambda x: -x[1]))
        L.append(f"- **{len(imgs)} images**, {_fmt_bytes(p['img_total_bytes'])} total")
        L.append(f"- **Formats:** {fmt}")
        L.append(f"- **Roles:** {rolesum}")
        if p["alt_coverage"] is not None:
            L.append(f"- **Alt-text coverage (homepage):** {p['alt_coverage']}% of `<img>` have `alt`")
        L.append("")
        if p["largest_images"]:
            L.append("**Largest images** (hero / feature candidates):\n")
            rows = [(f"`{i['name']}`", i["ext"].upper(), f"{i['w']}×{i['h']}", _fmt_bytes(i["bytes"]), i["role"])
                    for i in p["largest_images"]]
            L.append(_md_table(["File", "Format", "Dimensions", "Size", "Role"], rows) + "\n")
        svg = p["img_formats"].get("svg", 0)
        L.append("**How to apply:** "
                 + (f"the site leans on **{svg} SVG**(s) for crisp logos/icons; keep iconography vectorized. "
                    if svg else "")
                 + ("Use modern raster formats (WebP/AVIF) for photography and supply `alt` text on every "
                    "meaningful image for accessibility and SEO.")
                 + "\n")
    else:
        L.append("_No images captured in the static export._\n")

    # ── typography ──
    L.append("## Typography\n")
    if p["fonts_all"]:
        L.append("Font families in use and the role they play:\n")
        rows = [(f"`{f['family']}`", f["role"], f["count"]) for f in p["fonts_all"]]
        L.append(_md_table(["Font family", "Role", "Uses"], rows) + "\n")
    extras = []
    if p["weights"]:
        extras.append(f"**Weights:** {', '.join(p['weights'])}")
    if p["google_fonts"]:
        extras.append(f"**Google Fonts:** {len(p['google_fonts'])} request(s)")
    if p["font_faces"]:
        extras.append(f"**Self-hosted @font-face:** {len(p['font_faces'])}")
    if extras:
        L.append("- " + "\n- ".join(extras) + "\n")
    if p["type_scale"]:
        L.append(f"**Type scale (px):** {' · '.join(str(t['px']) + 'px' for t in p['type_scale'])}\n")
        L.append("**How to apply:** pair the display family with the largest sizes for headings and the "
                 "body/UI family with the smaller sizes for copy and labels; step sizes along the scale above "
                 "rather than inventing new ones.\n")

    # ── spacing ──
    if p["spacing"]:
        L.append("## Spacing\n")
        L.append("Most common spacing values (margin / padding / gap) — treat these as the spacing scale:\n")
        L.append(" · ".join(f"`{s['px']}px`" for s in p["spacing"]) + "\n")

    # ── components / buttons ──
    if p["buttons"]:
        L.append("## Components — Buttons\n")
        rows = []
        for b in p["buttons"]:
            rows.append((f"`{_html.escape(b['selector'])}`", f"`{b['bg'] or '—'}`",
                         f"`{b['fg'] or '—'}`", f"`{b['radius'] or '—'}`", f"`{b['padding'] or '—'}`"))
        L.append(_md_table(["Selector", "Background", "Text", "Radius", "Padding"], rows) + "\n")

    # ── layout ──
    if p["containers"] or p["breakpoints"]:
        L.append("## Layout\n")
        if p["containers"]:
            L.append(f"- **Container widths:** {' · '.join(f'`{w}px`' for w in p['containers'])}")
        if p["breakpoints"]:
            L.append(f"- **Breakpoints:** {' · '.join(f'`{b}px`' for b in p['breakpoints'])}")
        L.append("")

    # ── effects ──
    e = p["effects"]
    if e["gradients"] or p["radius"] or p["shadows"] or e["keyframes"]:
        L.append("## Effects\n")
        if p["radius"]:
            L.append(f"- **Radii:** {' · '.join(f'`{_html.escape(r)}`' for r in p['radius'])}")
        if p["shadows"]:
            L.append("- **Shadows:**")
            for s in p["shadows"]:
                L.append(f"  - `{_html.escape(s)}`")
        if e["gradients"]:
            L.append("- **Gradients:**")
            for g in e["gradients"]:
                L.append(f"  - `{_html.escape(g)}`")
        motion = []
        if e["transitions"]:
            motion.append(f"{e['transitions']} `transition` rules")
        if e["keyframes"]:
            motion.append(f"{len(e['keyframes'])} `@keyframes` ({', '.join(e['keyframes'][:6])})")
        if e["backdrop"]:
            motion.append("`backdrop-filter` (glass/blur)")
        if motion:
            L.append(f"- **Motion / effects:** {' · '.join(motion)}")
        L.append("")

    L.append("---\n")
    L.append("_Generated by the Framer / Web Export agent · styled with the design_space system. "
             "See the companion `styleguide.html` for a live, visual version._")
    return "\n".join(L) + "\n"


# ── render: styleguide.html ──────────────────────────────────
def _esc(s):
    return _html.escape(str(s), quote=True)


def render_styleguide_html(profile):
    p = profile

    prefix = (p.get("site_prefix") or "").strip("/")

    # synthesize @font-face only for LOCAL faces, with CSS-whitelisted names (anti-XSS)
    face_css = []
    for f in p["font_faces"][:24]:
        src = str(f["src"])
        if src.startswith("http"):
            continue  # remote CDN faces won't render reliably and risk injection
        src = src.replace('"', "").replace(")", "").replace("'", "")
        if prefix:
            src = f"{prefix}/{src}"
        face_css.append(
            "@font-face{font-family:'%s';font-weight:%s;font-style:%s;font-display:swap;src:url('%s');}"
            % (_css_font_name(f["family"]), _css_safe(f["weight"]) or "400", _css_safe(f["style"]) or "normal", src)
        )

    # Google Fonts — require an EXACT host match before emitting a same-origin <link>
    valid_google, google_families = [], set()
    for h in p["google_fonts"]:
        try:
            if urlparse(h).netloc.lower() == "fonts.googleapis.com":
                valid_google.append(h)
                for fam in re.findall(r"family=([^:&]+)", h):
                    google_families.add(fam.replace("+", " ").strip().lower())
        except Exception:
            pass
    google_links = "".join(f'<link rel="stylesheet" href="{_esc(h)}">' for h in valid_google[:4])

    local_face_families = {
        _css_font_name(f["family"]).lower() for f in p["font_faces"] if not str(f["src"]).startswith("http")
    }
    _SYSTEM = {"arial", "helvetica", "helvetica neue", "times", "times new roman", "georgia",
               "courier", "courier new", "verdana", "tahoma", "trebuchet ms", "georgia"}

    def _resolvable(fam):
        c = _css_font_name(fam).lower()
        low = fam.strip().lower()
        return c in local_face_families or low in google_families or low in _SYSTEM

    # semantic role cards
    roles_html = ""
    for r in p["roles"]:
        roles_html += (
            f'<div class="role"><div class="role-chip" style="background:{_esc(r["hex"])}"></div>'
            f'<div class="role-meta"><div class="role-name">{_esc(r["role"])}</div>'
            f'<code>{_esc(r["hex"])}</code><div class="dim">{_esc(r["note"])}</div></div></div>'
        )

    # color swatches with usage
    swatches = ""
    for c in p["colors"]:
        tag = "token" if c.get("token") else f'{c["count"]} uses'
        swatches += (
            f'<div class="sw"><div class="chip" style="background:{_esc(c["hex"])}">'
            f'<span style="color:{_text_on(c["hex"])}">{_esc(c["hex"])}</span></div>'
            f'<div class="m"><span>{tag}</span><span class="dim">{_esc(c.get("usage","—"))}</span></div></div>'
        )

    # imagery gallery
    gallery = ""
    for i in p["images"][:24]:
        dims = f'{i["w"]}×{i["h"]}' if i["w"] and i["h"] else i["ext"].upper()
        gallery += (
            f'<figure class="shot"><div class="shot-img"><img loading="lazy" src="{_esc(i["rel"])}" alt=""></div>'
            f'<figcaption><span>{_esc(i["role"])}</span><span class="dim">{i["ext"].upper()} · {dims}</span></figcaption></figure>'
        )

    # buttons
    buttons_html = ""
    for b in p["buttons"]:
        st = []
        if b["bg"]:
            st.append(f'background:{_esc(b["bg"])}')
        if b["fg"]:
            st.append(f'color:{_esc(b["fg"])}')
        if b["radius"]:
            st.append(f'border-radius:{_css_safe(b["radius"])}')
        if b["padding"]:
            st.append(f'padding:{_css_safe(b["padding"])}')
        buttons_html += (
            f'<div class="btn-card"><div class="btn-sample" style="{";".join(st)}">Button</div>'
            f'<code class="dim">{_esc(b["selector"])}</code></div>'
        )

    # gradients
    grad_html = ""
    for g in p["effects"]["gradients"]:
        grad_html += f'<div class="grad-card" style="background:{_css_safe(g)}"></div>'

    # token rows
    var_rows = ""
    for v in p["css_vars"]:
        chip = ""
        cols = _all_colors(v["value"])
        if cols:
            chip = f'<span class="tok-chip" style="background:{cols[0]}"></span>'
        var_rows += (
            f'<tr><td>{chip}<code>{_esc(v["name"])}</code></td>'
            f'<td><code>{_esc(v["value"])}</code></td><td class="dim">{v["kind"]}</td></tr>'
        )

    # type specimens — only render a live preview when the font is resolvable
    specimens = ""
    fam_list = [f["family"] for f in p["fonts_all"][:6]]
    if not fam_list:
        specimens = '<p class="dim">No font families detected in static CSS.</p>'
    for fam in fam_list:
        role = next((f["role"] for f in p["fonts_all"] if f["family"] == fam), "—")
        if _resolvable(fam):
            line = (
                f'<div class="spec-line" style="font-family:\'{_css_font_name(fam)}\',sans-serif">'
                f'AaBbCcGg — The quick brown fox 0123</div>'
            )
        else:
            line = '<div class="spec-line dim" style="font-size:13px">webfont not captured — preview unavailable</div>'
        specimens += (
            f'<div class="spec"><div class="spec-meta"><code>{_esc(fam)}</code>'
            f'<span class="dim"> · {_esc(role)}</span></div>{line}</div>'
        )

    # type scale — preview in a resolvable family if we have one
    scale_fam = next((_css_font_name(f) for f in fam_list if _resolvable(f)), "inherit")
    scale_html = ""
    for t in p["type_scale"]:
        scale_html += (
            f'<div class="scale-row"><span class="scale-tag">{t["px"]}px</span>'
            f'<span style="font-size:{min(t["px"],64)}px;font-family:\'{scale_fam}\',sans-serif">Ag</span></div>'
        )

    # spacing bars
    space_html = ""
    for s in p["spacing"]:
        space_html += (
            f'<div class="space-row"><div class="space-bar" style="width:{min(s["px"],240)}px"></div>'
            f'<span class="dim">{s["px"]}px</span></div>'
        )

    # radius samples
    radius_html = ""
    for r in p["radius"]:
        radius_html += f'<div class="rad-card" style="border-radius:{_css_safe(r)}"><span class="dim">{_esc(r)}</span></div>'

    # shadow samples
    shadow_html = ""
    for s in p["shadows"]:
        shadow_html += f'<div class="shadow-card" style="box-shadow:{_css_safe(s)}"><span class="dim">shadow</span></div>'

    # breakpoints
    bp_html = " ".join(f'<span class="pill">{b}px</span>' for b in p["breakpoints"]) or '<span class="dim">none</span>'

    a = p["assets"]
    meta_line = f"{p['pages'] or '—'} pages · {a['total']} assets · {a['img']} images · {a['font']} fonts"

    _n = [0]

    def section(title, body, intro=""):
        _n[0] += 1
        intro_html = f'<p class="sec-intro">{intro}</p>' if intro else ""
        return (
            f'<section class="block"><div class="sec-head"><span class="sec-num">{_n[0]:02d}</span>'
            f'<h2>{title}</h2></div>{intro_html}{body}</section>'
        )

    color_body = ""
    if roles_html:
        color_body += f'<div class="sub-head">Semantic roles — the job each color does</div><div class="roles">{roles_html}</div>'
    color_body += '<div class="sub-head">Palette &amp; usage</div>'
    color_body += f'<div class="sw-grid">{swatches or "<p class=dim>No static colors detected.</p>"}</div>'
    color_intro = "Core colors by role, then the full palette with where each one is actually used."
    if p.get("accent"):
        color_intro += " Reserve the accent for interaction and emphasis — not large fills."
    color_section = section("Color", color_body, color_intro)

    token_section = section(
        "Design Tokens",
        f'<table class="tbl"><thead><tr><th>Token</th><th>Value</th><th>Kind</th></tr></thead>'
        f'<tbody>{var_rows}</tbody></table>',
        "CSS custom properties exposed by the site — prefer these named tokens when reproducing the look.",
    ) if p["css_vars"] else ""

    type_section = section(
        "Typography",
        f'<div class="specimens">{specimens}</div>'
        + (f'<div class="sub-head">Type scale</div><div class="scale">{scale_html}</div>' if scale_html else ""),
        "Font families and their role. Pair the display family with the largest sizes; step along the scale "
        "rather than inventing sizes.",
    )

    space_section = section("Spacing", f'<div class="spacing">{space_html}</div>',
                            "The de-facto spacing scale (margin / padding / gap). Compose layouts from these steps.") if space_html else ""

    img_section = ""
    if p["images"]:
        fmt = " · ".join(f"{n} {ext.upper()}" for ext, n in sorted(p["img_formats"].items(), key=lambda x: -x[1]))
        alt = f' · alt coverage {p["alt_coverage"]}% (homepage)' if p["alt_coverage"] is not None else ""
        sampled = f' · sampled first {len(p["images"])} of {p["assets"]["img"]}' if p["assets"]["img"] > len(p["images"]) else ""
        stats = (f'<div class="img-stats">{len(p["images"])} images · {_fmt_bytes(p["img_total_bytes"])} · {fmt}{alt}{sampled}</div>')
        img_section = section("Imagery", stats + f'<div class="gallery">{gallery}</div>',
                              "How the site uses imagery — logos, icons, and photography. Keep iconography "
                              "vectorized (SVG); use WebP/AVIF for photos and always supply alt text.")

    comp_section = section("Components — Buttons", f'<div class="btn-grid">{buttons_html}</div>',
                           "Reconstructed from the site's button styles.") if buttons_html else ""

    layout_bits = ""
    if p["containers"]:
        layout_bits += f'<div class="sub-head">Container widths</div><div class="bps">' + \
            "".join(f'<span class="pill">{w}px</span>' for w in p["containers"]) + "</div>"
    if p["breakpoints"]:
        layout_bits += f'<div class="sub-head">Breakpoints</div><div class="bps">' + \
            "".join(f'<span class="pill">{b}px</span>' for b in p["breakpoints"]) + "</div>"
    layout_section = section("Layout", layout_bits, "Max content widths and responsive breakpoints.") if layout_bits else ""

    fx = ""
    if radius_html:
        fx += f'<div class="sub-head">Radius</div><div class="rad-grid">{radius_html}</div>'
    if shadow_html:
        fx += f'<div class="sub-head">Shadows</div><div class="shadow-grid">{shadow_html}</div>'
    if grad_html:
        fx += f'<div class="sub-head">Gradients</div><div class="grad-grid">{grad_html}</div>'
    e = p["effects"]
    motion = []
    if e["transitions"]:
        motion.append(f'{e["transitions"]} transition rules')
    if e["keyframes"]:
        motion.append(f'{len(e["keyframes"])} @keyframes')
    if e["backdrop"]:
        motion.append("backdrop-filter (glass/blur)")
    if motion:
        fx += f'<div class="sub-head">Motion</div><div class="bps">' + \
            "".join(f'<span class="pill">{_esc(m)}</span>' for m in motion) + "</div>"
    fx_section = section("Effects", fx, "Radii, shadows, gradients and motion — the finishing layer.") if fx else ""

    sections_html = "".join([color_section, token_section, type_section, space_section,
                             img_section, comp_section, layout_section, fx_section])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_esc(p['site'])} — Style Reference</title>
<link rel="stylesheet" href="{DS_CSS}">
{google_links}
<style>
{''.join(face_css)}
.wrap {{ max-width: 1000px; margin: 0 auto; padding: 0 var(--ds-frame-x, 56px) 120px; }}
.guide-hero {{ padding: 90px 0 60px; border-bottom: 1px solid var(--ds-line); }}
.guide-hero h1 {{ font-family: var(--ds-font-display); font-weight: 700; font-size: clamp(34px,5vw,64px); letter-spacing: -0.035em; line-height: 1; }}
.guide-hero .u {{ color: var(--ds-sub); font-size: 13px; margin-top: 20px; word-break: break-all; }}
.guide-hero .meta {{ color: var(--ds-dim); font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; margin-top: 10px; }}
.block {{ padding: 64px 0; border-bottom: 1px solid var(--ds-line); }}
.sec-head {{ display: flex; align-items: baseline; gap: 14px; margin-bottom: 32px; }}
.sec-num {{ font-size: 11px; letter-spacing: 0.16em; color: var(--ds-accent); }}
.sec-head h2 {{ font-family: var(--ds-font-display); font-weight: 700; font-size: clamp(22px,2.4vw,32px); letter-spacing: -0.025em; }}
.sec-intro {{ color: var(--ds-sub); font-size: 13px; line-height: 1.8; max-width: 620px; margin: -18px 0 30px; }}
.sub-head {{ font-size: 11px; letter-spacing: 0.16em; text-transform: uppercase; color: var(--ds-dim); margin: 38px 0 18px; }}
.primary-cb {{ display: flex; gap: 14px; margin-bottom: 22px; flex-wrap: wrap; }}
.pc {{ display: flex; flex-direction: column; gap: 6px; border: 1px solid var(--ds-line); border-radius: 10px; padding: 14px 18px; }}
.pc .dim {{ font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; }}
.sw-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px,1fr)); gap: 12px; }}
.sw {{ border: 1px solid var(--ds-line); border-radius: 10px; overflow: hidden; }}
.sw .chip {{ height: 78px; display: flex; align-items: flex-end; padding: 8px 10px; font-family: var(--ds-font-mono); font-size: 11px; }}
.sw .m {{ padding: 9px 11px; font-size: 10px; color: var(--ds-sub); letter-spacing: 0.04em; display: flex; flex-direction: column; gap: 3px; }}
.tbl {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
.tbl th, .tbl td {{ text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--ds-line); vertical-align: top; }}
.tbl th {{ color: var(--ds-dim); text-transform: uppercase; letter-spacing: 0.1em; font-size: 10px; font-weight: 400; }}
.tbl code, code {{ font-family: var(--ds-font-mono); font-size: 11.5px; color: var(--ds-ice); }}
.dim {{ color: var(--ds-dim); }}
.tok-chip {{ display: inline-block; width: 11px; height: 11px; border-radius: 3px; margin-right: 8px; vertical-align: middle; border: 1px solid var(--ds-line); }}
.specimens {{ display: flex; flex-direction: column; gap: 4px; }}
.spec {{ padding: 18px 0; border-bottom: 1px solid var(--ds-line); }}
.spec-meta {{ font-family: var(--ds-font-mono); font-size: 11px; margin-bottom: 12px; }}
.spec-line {{ font-size: clamp(22px,3vw,40px); line-height: 1.1; }}
.scale {{ display: flex; flex-direction: column; gap: 6px; }}
.scale-row {{ display: flex; align-items: baseline; gap: 18px; padding: 8px 0; border-bottom: 1px solid var(--ds-line); }}
.scale-tag {{ font-family: var(--ds-font-mono); font-size: 11px; color: var(--ds-dim); width: 60px; }}
.spacing {{ display: flex; flex-direction: column; gap: 10px; }}
.space-row {{ display: flex; align-items: center; gap: 16px; }}
.space-bar {{ height: 14px; background: linear-gradient(90deg, var(--ds-accent), var(--ds-lavender)); border-radius: 3px; }}
.rad-grid, .shadow-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px,1fr)); gap: 14px; }}
.rad-card {{ height: 90px; border: 1px solid var(--ds-line); display: flex; align-items: flex-end; padding: 10px; font-size: 10px; }}
.shadow-card {{ height: 90px; background: #141414; border-radius: 10px; display: flex; align-items: flex-end; padding: 10px; font-size: 10px; }}
.shadow-grid {{ padding: 10px; }}
.pill {{ display: inline-block; font-family: var(--ds-font-mono); font-size: 11px; color: var(--ds-sub); border: 1px solid var(--ds-line); border-radius: 100px; padding: 6px 14px; margin: 0 6px 6px 0; }}
.roles {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px,1fr)); gap: 12px; margin-bottom: 8px; }}
.role {{ display: flex; gap: 12px; align-items: center; border: 1px solid var(--ds-line); border-radius: 10px; padding: 12px 14px; }}
.role-chip {{ width: 40px; height: 40px; border-radius: 8px; border: 1px solid var(--ds-line); flex-shrink: 0; }}
.role-name {{ font-size: 12px; color: var(--ds-ink); margin-bottom: 3px; }}
.role-meta code {{ font-size: 11px; }}
.role-meta .dim {{ font-size: 10.5px; margin-top: 3px; }}
.gallery {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(160px,1fr)); gap: 14px; }}
.shot {{ border: 1px solid var(--ds-line); border-radius: 10px; overflow: hidden; }}
.shot-img {{ height: 120px; display: flex; align-items: center; justify-content: center; background: repeating-conic-gradient(#141414 0% 25%, #0e0e0e 0% 50%) 50% / 18px 18px; }}
.shot-img img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
.shot figcaption {{ padding: 9px 11px; font-size: 10px; display: flex; flex-direction: column; gap: 3px; color: var(--ds-sub); }}
.img-stats {{ font-family: var(--ds-font-mono); font-size: 11px; color: var(--ds-dim); margin-bottom: 22px; }}
.btn-grid {{ display: flex; gap: 16px; flex-wrap: wrap; }}
.btn-card {{ display: flex; flex-direction: column; gap: 10px; align-items: flex-start; }}
.btn-sample {{ font-family: var(--ds-font-mono); font-size: 12px; padding: 12px 22px; border-radius: 8px; background: #1a1a1a; color: var(--ds-ink); }}
.grad-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(170px,1fr)); gap: 14px; }}
.grad-card {{ height: 90px; border-radius: 10px; border: 1px solid var(--ds-line); }}
.foot {{ padding: 40px 0; color: var(--ds-dim); font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; }}
</style>
</head>
<body class="ds">
<div id="cur-dot"></div><div id="cur-ring"></div>
<div class="wrap">
  <div class="guide-hero">
    <div class="ds-eyebrow">Style reference · auto-generated</div>
    <h1 style="margin-top:22px">{_esc(p['site'])}</h1>
    <div class="u">{_esc(p['url'])}</div>
    <div class="meta">{_esc(meta_line)}</div>
  </div>
  {sections_html}
  <div class="foot">Generated by the Framer / Web Export agent · design_space system</div>
</div>
<script src="{DS_JS}" defer></script>
</body>
</html>
"""


# ── public entry ─────────────────────────────────────────────
def generate_style_docs(site_dir, base_url, pages_count=None, docs_dir=None):
    site_dir = Path(site_dir)
    docs_dir = Path(docs_dir) if docs_dir else site_dir
    docs_dir.mkdir(parents=True, exist_ok=True)
    profile = extract_profile(site_dir, base_url, pages_count, docs_dir)
    name = page_name_for(base_url)

    md = render_design_md(profile)
    md_name = f"{name}-design.md"
    (docs_dir / md_name).write_text(md, encoding="utf-8")

    guide = render_styleguide_html(profile)
    guide_name = f"{name}-styleguide.html"
    (docs_dir / guide_name).write_text(guide, encoding="utf-8")

    return {"design_md": md_name, "styleguide_html": guide_name, "profile": profile}
