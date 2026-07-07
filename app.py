#!/usr/bin/env python3
"""
Framer Export — Web UI
"""

import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from urllib.parse import urlparse

from flask import Flask, render_template_string, request, jsonify, send_file, Response, abort

from framer_export import FramerExporter
from generic_export import GenericExporter
import style_extractor

app = Flask(__name__)

EXPORT_DIR = Path(__file__).parent / "exports"
EXPORT_DIR.mkdir(exist_ok=True)

# ── Design system (single source of truth) ──────────────────
# The UI is styled by the canonical design_space stylesheet generated
# from design.md. We serve it live from that directory so that when
# design.md changes and design-system.css/js are updated, this tool
# reflects the change with no copy step. A local ./design-system/
# copy is used as a fallback if the canonical dir is unavailable.
DESIGN_SYSTEM_DIRS = [
    Path("/Users/julianwohlleber/design-space-studio"),
    Path(__file__).parent / "design-system",
]


def _design_system_file(name):
    for base in DESIGN_SYSTEM_DIRS:
        candidate = base / name
        if candidate.exists():
            return candidate
    return None


jobs = {}

HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Framer Export</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="/design-system.css">
<style>
  /* page-specific layout only — all visual tokens/components come from design-system.css */
  html, body { min-height: 100%; }
  .wrap { max-width: 640px; margin: 0 auto; padding: 0 24px 80px; }

  .masthead { display: flex; justify-content: space-between; align-items: center; padding: 26px 0 0; }
  .masthead .mk { font-family: var(--ds-font-mono); font-size: 13px; letter-spacing: 0.04em; color: var(--ds-dim); }
  .masthead .mk b { color: var(--ds-ink); font-weight: 400; }

  .hero { padding: 64px 0 36px; }
  .hero .ds-eyebrow { margin-bottom: 22px; }
  .hero h1 { margin-bottom: 22px; }
  .hero .ds-sub { max-width: 480px; }

  .row { display: flex; gap: 10px; margin-bottom: 18px; }
  .row .ds-field { flex: 1; }
  @media (max-width: 560px) { .row { flex-direction: column; } }

  .opts { display: flex; align-items: center; gap: 22px; flex-wrap: wrap; margin-bottom: 30px; }
  .opt { display: flex; align-items: center; gap: 9px; cursor: none; user-select: none; }
  .opt span { font-size: 12px; letter-spacing: 0.04em; color: var(--ds-sub); }
  .opt-pages { display: flex; align-items: center; gap: 9px; }
  .opt-pages > span { font-size: 11px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--ds-dim); }

  .status { padding: 22px; display: none; }
  .status.visible { display: block; }
  .status-head { display: flex; align-items: center; gap: 11px; margin-bottom: 16px; }
  .status-head .t { font-size: 13px; color: var(--ds-ink); letter-spacing: 0.02em; }
  .log { font-family: var(--ds-font-mono); font-size: 12px; color: var(--ds-dim); line-height: 1.85; margin-top: 14px; max-height: 220px; overflow-y: auto; }
  .log-line { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .log-line.done { color: var(--ds-accent); }
  .log-line.err { color: var(--ds-ink); }
  .log-line.err::before { content: '\2715  '; color: var(--ds-dim); }

  #downloadBtn { display: none; width: 100%; justify-content: center; margin-top: 18px; }
  #downloadBtn.visible { display: inline-flex; }

  .foot { display: flex; justify-content: space-between; margin-top: 40px; padding-top: 24px; }
  .foot span { font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; color: var(--ds-dim); }

  .tabs { display: inline-flex; gap: 4px; padding: 4px; border: 1px solid var(--ds-line); border-radius: 100px; margin-top: 34px; }
  .tab { font-family: var(--ds-font-mono); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ds-dim); background: transparent; border: none; border-radius: 100px; padding: 9px 18px; cursor: none; transition: color .2s, background .2s; }
  .tab.active { color: var(--ds-bg); background: var(--ds-ink); }
  .tab:not(.active):hover { color: var(--ds-ink); }

  .doc-actions { display: none; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
  .doc-actions.visible { display: flex; }
</style>
</head>
<body class="ds">

<div id="cur-dot"></div>
<div id="cur-ring"></div>

<div class="wrap">

  <div class="masthead">
    <div class="mk"><b>framer</b>_export</div>
    <div class="ds-status"><span class="ds-avail-dot"></span>Local &middot; Ready</div>
  </div>

  <div class="tabs" role="tablist">
    <button class="tab active" id="tab-framer" onclick="setTab('framer')">Framer sites</button>
    <button class="tab" id="tab-generic" onclick="setTab('generic')">Other websites</button>
  </div>

  <div class="hero">
    <div class="ds-eyebrow" id="heroEyebrow">Self-hosted &middot; animations &middot; fonts &middot; images</div>
    <h1 class="ds-h1" id="heroTitle">Framer, <span class="ds-hl">exported</span>.</h1>
    <p class="ds-sub" id="heroSub">Paste a Framer site URL. Get a clean, self-hosted HTML / CSS / JS bundle &mdash; animations, transitions, fonts and images intact. Deploy anywhere.</p>
  </div>

  <div class="row">
    <input type="text" id="url" class="ds-field" placeholder="https://yoursite.framer.website" autofocus>
    <button class="ds-btn" id="exportBtn" onclick="startExport()">
      <span id="exportLabel">Export</span>
      <svg width="14" height="14" fill="none" viewBox="0 0 14 14"><path d="M2 7h10M8 3l4 4-4 4" stroke="#0b0b0b" stroke-width="1.4" stroke-linecap="round"/></svg>
    </button>
  </div>

  <div class="opts">
    <label class="opt" data-cursor-hover>
      <input type="checkbox" id="stripAnalytics" class="ds-check" checked>
      <span>Strip analytics</span>
    </label>
    <label class="opt" data-cursor-hover>
      <input type="checkbox" id="singlePage" class="ds-check">
      <span>Single page</span>
    </label>
    <div class="opt-pages">
      <span>Max pages</span>
      <select id="maxPages" class="ds-select">
        <option value="10">10</option>
        <option value="50">50</option>
        <option value="100">100</option>
        <option value="300" selected>300</option>
      </select>
    </div>
  </div>

  <div class="status ds-card" id="statusCard">
    <div class="status-head">
      <div class="ds-spinner" id="spinner"></div>
      <div class="t" id="statusTitle">Starting export...</div>
    </div>
    <div class="ds-progress"><i id="progressFill"></i></div>
    <div class="log" id="log"></div>
  </div>

  <button class="ds-btn" id="downloadBtn" onclick="downloadZip()">
    <span>Download ZIP</span>
    <svg width="14" height="14" fill="none" viewBox="0 0 14 14"><path d="M7 2v8M3 6l4 4 4-4M2 12h10" stroke="#0b0b0b" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
  </button>

  <div class="doc-actions" id="docActions">
    <a class="ds-btn-ghost" id="viewStyleguide" target="_blank" rel="noopener">View styleguide.html</a>
    <a class="ds-btn-ghost" id="viewDesign" target="_blank" rel="noopener">View design.md</a>
  </div>

  <div class="foot ds-hairline">
    <span>Framer &rarr; HTML</span>
    <span>Animations &middot; Fonts &middot; Images</span>
  </div>

</div>

<script src="/design-system.js" defer></script>
<script>
let currentJobId = null;
let pollInterval = null;
let currentMode = 'framer';

const TAB_COPY = {
  framer: {
    eyebrow: 'Self-hosted · animations · fonts · images',
    title: 'Framer, <span class="ds-hl">exported</span>.',
    sub: 'Paste a Framer site URL. Get a clean, self-hosted HTML / CSS / JS bundle — animations, transitions, fonts and images intact. Deploy anywhere.',
    placeholder: 'https://yoursite.framer.website'
  },
  generic: {
    eyebrow: 'Any website · index + subpages · assets',
    title: 'Any site, <span class="ds-hl">mirrored</span>.',
    sub: 'Paste any website URL. Download its index and subpages with CSS, JS, fonts and images rewritten for self-hosting. Deploy anywhere.',
    placeholder: 'https://example.com'
  }
};

function setTab(mode) {
  currentMode = mode;
  document.getElementById('tab-framer').classList.toggle('active', mode === 'framer');
  document.getElementById('tab-generic').classList.toggle('active', mode === 'generic');
  const c = TAB_COPY[mode];
  document.getElementById('heroEyebrow').textContent = c.eyebrow;
  document.getElementById('heroTitle').innerHTML = c.title;
  document.getElementById('heroSub').textContent = c.sub;
  document.getElementById('url').placeholder = c.placeholder;
}

function setExporting(on) {
  const btn = document.getElementById('exportBtn');
  btn.disabled = on;
  document.getElementById('exportLabel').textContent = on ? 'Exporting' : 'Export';
}

function startExport() {
  const url = document.getElementById('url').value.trim();
  if (!url) return;

  setExporting(true);
  document.getElementById('statusCard').classList.add('visible');
  document.getElementById('downloadBtn').classList.remove('visible');
  document.getElementById('docActions').classList.remove('visible');
  document.getElementById('log').innerHTML = '';
  document.getElementById('progressFill').style.width = '0%';
  document.getElementById('spinner').style.display = 'block';
  document.getElementById('statusTitle').textContent = 'Starting export...';

  const body = {
    url: url,
    mode: currentMode,
    max_pages: document.getElementById('singlePage').checked ? 1 : parseInt(document.getElementById('maxPages').value),
    strip_analytics: document.getElementById('stripAnalytics').checked
  };

  fetch('/api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  })
  .then(function (r) { return r.json(); })
  .then(function (data) {
    currentJobId = data.job_id;
    pollInterval = setInterval(pollStatus, 1000);
  })
  .catch(function (err) {
    addLog('Failed to start export: ' + err, 'err');
    setExporting(false);
  });
}

function pollStatus() {
  if (!currentJobId) return;
  fetch('/api/status/' + currentJobId)
  .then(function (r) { return r.json().then(function (data) { return { ok: r.ok, data: data }; }); })
  .then(function (res) {
    const data = res.data || {};
    const known = data.status === 'running' || data.status === 'done' || data.status === 'error';
    if (!res.ok || !known) {
      clearInterval(pollInterval);
      document.getElementById('spinner').style.display = 'none';
      document.getElementById('statusTitle').textContent = 'Export unavailable';
      setExporting(false);
      addLog(data.error || 'Lost the export job (the server may have restarted). Please export again.', 'err');
      return;
    }
    document.getElementById('statusTitle').textContent = data.stage || 'Working...';
    document.getElementById('progressFill').style.width = (data.progress || 0) + '%';

    const logEl = document.getElementById('log');
    logEl.innerHTML = '';
    (data.log || []).forEach(function (line) {
      const div = document.createElement('div');
      div.className = 'log-line';
      div.textContent = line;
      logEl.appendChild(div);
    });
    logEl.scrollTop = logEl.scrollHeight;

    if (data.status === 'done') {
      clearInterval(pollInterval);
      document.getElementById('spinner').style.display = 'none';
      document.getElementById('statusTitle').textContent = 'Export complete';
      document.getElementById('progressFill').style.width = '100%';
      document.getElementById('downloadBtn').classList.add('visible');
      setExporting(false);
      addLog('Ready to download (' + data.pages + ' pages, ' + data.assets + ' assets)', 'done');
      if (data.styleguide_html) {
        document.getElementById('viewStyleguide').href = '/api/doc/' + currentJobId + '/styleguide';
        document.getElementById('viewDesign').href = '/api/doc/' + currentJobId + '/design';
        document.getElementById('docActions').classList.add('visible');
      }
      if (window.DesignSystem) window.DesignSystem.rebind();
    } else if (data.status === 'error') {
      clearInterval(pollInterval);
      document.getElementById('spinner').style.display = 'none';
      document.getElementById('statusTitle').textContent = 'Export failed';
      setExporting(false);
      addLog(data.error || 'Unknown error', 'err');
    }
  })
  .catch(function (err) {
    clearInterval(pollInterval);
    document.getElementById('spinner').style.display = 'none';
    document.getElementById('statusTitle').textContent = 'Export failed';
    setExporting(false);
    addLog('Status check failed: ' + err, 'err');
  });
}

function addLog(text, cls) {
  const logEl = document.getElementById('log');
  const div = document.createElement('div');
  div.className = 'log-line' + (cls ? ' ' + cls : '');
  div.textContent = text;
  logEl.appendChild(div);
  logEl.scrollTop = logEl.scrollHeight;
}

function downloadZip() {
  if (currentJobId) window.location.href = '/api/download/' + currentJobId;
}

document.getElementById('url').addEventListener('keydown', function (e) {
  if (e.key === 'Enter') startExport();
});
</script>
</body>
</html>
"""


def _run_framer(job, url, output_dir, max_pages, strip_analytics):
    exporter = FramerExporter(url=url, output_dir=str(output_dir), max_pages=max_pages, workers=10)
    exporter.strip_analytics = strip_analytics

    job["stage"] = "Fetching homepage..."
    job["progress"] = 10
    home = exporter._fetch_page("/")
    if not home:
        job["status"] = "error"
        job["error"] = "Could not fetch homepage. Is the URL correct?"
        return None

    job["stage"] = "Discovering pages..."
    job["progress"] = 20
    exporter._discover_pages(home)
    job["log"].append(f"Found {len(exporter.discovered_pages)} pages")

    job["stage"] = "Downloading pages..."
    job["progress"] = 32
    exporter._download_all_pages()
    job["log"].append(f"Downloaded {len(exporter.page_htmls)} pages")

    job["stage"] = "Downloading assets (HTML)..."
    job["progress"] = 44
    exporter._collect_and_download_assets()

    job["stage"] = "Downloading assets (JS/CSS)..."
    job["progress"] = 58
    exporter._scan_downloaded_assets_for_more()
    job["log"].append(f"Total assets: {len(exporter.downloaded_assets)}")
    if exporter.failed_downloads:
        job["log"].append(f"Skipped {len(exporter.failed_downloads)} unreachable")

    job["stage"] = "Rewriting URLs..."
    job["progress"] = 74
    exporter._rewrite_all_urls()
    exporter._rewrite_all_asset_files()

    job["pages"] = len(exporter.page_htmls)
    job["assets"] = len(exporter.downloaded_assets)
    return exporter


def _run_generic(job, url, output_dir, max_pages, strip_analytics):
    exporter = GenericExporter(url=url, output_dir=str(output_dir), max_pages=max_pages, workers=10)
    exporter.strip_analytics = strip_analytics

    job["stage"] = "Fetching homepage..."
    job["progress"] = 10
    home = exporter._fetch_page("/")
    if not home:
        job["status"] = "error"
        job["error"] = "Could not fetch homepage. Is the URL correct?"
        return None

    job["stage"] = "Discovering pages..."
    job["progress"] = 20
    exporter._discover_pages(home)
    job["log"].append(f"Found {len(exporter.discovered_pages)} pages")

    job["stage"] = "Downloading pages..."
    job["progress"] = 32
    exporter._download_all_pages()
    job["log"].append(f"Downloaded {len(exporter.page_htmls)} pages")

    job["stage"] = "Downloading assets (HTML)..."
    job["progress"] = 46
    exporter._collect_and_download_assets()

    job["stage"] = "Downloading assets (CSS chain)..."
    job["progress"] = 60
    exporter._scan_downloaded_assets_for_more()
    job["log"].append(f"Total assets: {len(exporter.downloaded_assets)}")
    if exporter.failed_downloads:
        job["log"].append(f"Skipped {len(exporter.failed_downloads)} unreachable")

    job["stage"] = "Rewriting URLs..."
    job["progress"] = 74
    exporter._rewrite_all(strip_analytics=strip_analytics)

    job["pages"] = len(exporter.page_htmls)
    job["assets"] = len(exporter.downloaded_assets)
    return exporter


def run_export(job_id, url, max_pages, strip_analytics, mode):
    job = jobs[job_id]
    job["log"] = []
    job["stage"] = "Initializing..."
    job["progress"] = 5

    output_dir = EXPORT_DIR / job_id

    try:
        if not url.startswith("http"):
            url = f"https://{url}"

        if mode == "generic":
            exporter = _run_generic(job, url, output_dir, max_pages, strip_analytics)
        else:
            exporter = _run_framer(job, url, output_dir, max_pages, strip_analytics)

        if exporter is None or job.get("status") == "error":
            return

        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"

        # style reference docs — generated for BOTH modes, before zipping.
        # An add-on: never fail a good export if doc generation hiccups.
        job["stage"] = "Generating design.md + styleguide.html..."
        job["progress"] = 88
        try:
            docs = style_extractor.generate_style_docs(
                exporter.site_dir, base_url, job.get("pages"), docs_dir=output_dir)
            job["design_md"] = docs["design_md"]
            job["styleguide_html"] = docs["styleguide_html"]
            job["log"].append(f"Generated {docs['design_md']} + {docs['styleguide_html']}")
        except Exception as e:
            job["log"].append(f"Style docs skipped: {e}")

        job["stage"] = "Creating ZIP..."
        job["progress"] = 94
        zip_path = exporter._create_zip()

        job["status"] = "done"
        job["progress"] = 100
        job["zip_path"] = str(zip_path)
        job["log"].append("Done!")

    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/design-system.css")
def design_system_css():
    f = _design_system_file("design-system.css")
    if not f:
        abort(404)
    return Response(f.read_text(encoding="utf-8"), mimetype="text/css")


@app.route("/design-system.js")
def design_system_js():
    f = _design_system_file("design-system.js")
    if not f:
        abort(404)
    return Response(f.read_text(encoding="utf-8"), mimetype="application/javascript")


@app.route("/api/export", methods=["POST"])
def api_export():
    data = request.json
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "URL required"}), 400

    mode = data.get("mode", "framer")
    if mode not in ("framer", "generic"):
        mode = "framer"

    try:
        max_pages = int(data.get("max_pages", 300))
    except (TypeError, ValueError):
        return jsonify({"error": "max_pages must be an integer"}), 400
    max_pages = max(1, min(max_pages, 1000))

    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {
        "status": "running",
        "stage": "Starting...",
        "progress": 0,
        "log": [],
        "url": url,
        "mode": mode,
    }

    thread = threading.Thread(
        target=run_export,
        args=(job_id, url, max_pages, data.get("strip_analytics", True), mode),
        daemon=True,
    )
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/api/doc/<job_id>/styleguide")
def api_doc_styleguide(job_id):
    job = jobs.get(job_id)
    if not job or not job.get("styleguide_html"):
        abort(404)
    f = EXPORT_DIR / job_id / job["styleguide_html"]
    if not f.exists():
        abort(404)
    return Response(f.read_text(encoding="utf-8"), mimetype="text/html; charset=utf-8")


@app.route("/api/doc/<job_id>/design")
def api_doc_design(job_id):
    job = jobs.get(job_id)
    if not job or not job.get("design_md"):
        abort(404)
    f = EXPORT_DIR / job_id / job["design_md"]
    if not f.exists():
        abort(404)
    return Response(f.read_text(encoding="utf-8"), mimetype="text/markdown; charset=utf-8")


@app.route("/api/doc/<job_id>/Website/<path:sub>")
def api_doc_site_asset(job_id, sub):
    """Serve mirrored-site files so the previewed styleguide's images/fonts resolve."""
    if job_id not in jobs:
        abort(404)
    base = (EXPORT_DIR / job_id / "Website").resolve()
    target = (base / sub).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        abort(404)
    if not target.is_file():
        abort(404)
    return send_file(target)


@app.route("/api/status/<job_id>")
def api_status(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/api/download/<job_id>")
def api_download(job_id):
    job = jobs.get(job_id)
    if not job:
        return """<html><body style="font-family:system-ui;padding:40px;background:#0a0a0a;color:#e8e8e8">
        <h2>Export expired</h2><p>The server was restarted. <a href="/" style="color:#22c55e">Go back</a> and export again.</p>
        </body></html>""", 404
    if job["status"] != "done":
        return jsonify({"error": "Export still running", "status": job["status"]}), 202

    zip_path = job.get("zip_path")
    if not zip_path or not Path(zip_path).exists():
        return jsonify({"error": "ZIP not found"}), 404

    return send_file(
        zip_path,
        as_attachment=True,
        download_name=Path(zip_path).name,
        mimetype="application/zip",
    )


if __name__ == "__main__":
    print("\n  Framer Export UI")
    print("  http://localhost:4242\n")
    app.run(host="0.0.0.0", port=4242, debug=False)
