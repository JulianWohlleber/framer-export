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

from flask import Flask, render_template_string, request, jsonify, send_file

from framer_export import FramerExporter

app = Flask(__name__)

EXPORT_DIR = Path(__file__).parent / "exports"
EXPORT_DIR.mkdir(exist_ok=True)

jobs = {}

HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Framer Export</title>
<style>
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

  :root {
    --bg: #0a0a0a;
    --surface: #141414;
    --surface-2: #1e1e1e;
    --border: #2a2a2a;
    --text: #e8e8e8;
    --text-dim: #888;
    --accent: #fff;
    --accent-dim: rgba(255,255,255,0.08);
    --green: #22c55e;
    --red: #ef4444;
    --radius: 12px;
  }

  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
    -webkit-font-smoothing: antialiased;
  }

  .container {
    width: 100%;
    max-width: 520px;
  }

  h1 {
    font-size: 28px;
    font-weight: 600;
    letter-spacing: -0.5px;
    margin-bottom: 6px;
  }

  .subtitle {
    color: var(--text-dim);
    font-size: 15px;
    margin-bottom: 32px;
    line-height: 1.5;
  }

  .input-group {
    display: flex;
    gap: 8px;
    margin-bottom: 16px;
  }

  input[type="text"] {
    flex: 1;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px 16px;
    color: var(--text);
    font-size: 15px;
    outline: none;
    transition: border-color 0.15s;
  }

  input[type="text"]:focus {
    border-color: #444;
  }

  input[type="text"]::placeholder {
    color: #555;
  }

  button {
    background: var(--accent);
    color: var(--bg);
    border: none;
    border-radius: var(--radius);
    padding: 14px 24px;
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s;
    white-space: nowrap;
  }

  button:hover { opacity: 0.85; }
  button:active { opacity: 0.7; }
  button:disabled {
    opacity: 0.3;
    cursor: not-allowed;
  }

  .options {
    display: flex;
    gap: 16px;
    margin-bottom: 24px;
    flex-wrap: wrap;
  }

  .option {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    color: var(--text-dim);
    cursor: pointer;
    user-select: none;
  }

  .option input[type="checkbox"] {
    appearance: none;
    width: 18px;
    height: 18px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--surface);
    cursor: pointer;
    position: relative;
    flex-shrink: 0;
  }

  .option input[type="checkbox"]:checked {
    background: var(--accent);
    border-color: var(--accent);
  }

  .option input[type="checkbox"]:checked::after {
    content: '';
    position: absolute;
    left: 5px; top: 2px;
    width: 5px; height: 9px;
    border: solid var(--bg);
    border-width: 0 2px 2px 0;
    transform: rotate(45deg);
  }

  select {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
    color: var(--text);
    font-size: 14px;
    outline: none;
    cursor: pointer;
  }

  .page-limit {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
    color: var(--text-dim);
  }

  .status-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 20px;
    display: none;
    margin-top: 8px;
  }

  .status-card.visible { display: block; }

  .status-header {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 12px;
  }

  .spinner {
    width: 18px; height: 18px;
    border: 2px solid var(--border);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  @keyframes spin { to { transform: rotate(360deg); } }

  .status-title {
    font-size: 15px;
    font-weight: 500;
  }

  .progress-bar {
    height: 3px;
    background: var(--surface-2);
    border-radius: 2px;
    overflow: hidden;
    margin-bottom: 12px;
  }

  .progress-fill {
    height: 100%;
    background: var(--accent);
    border-radius: 2px;
    transition: width 0.4s ease;
    width: 0%;
  }

  .log {
    font-family: 'SF Mono', 'Fira Code', monospace;
    font-size: 13px;
    color: var(--text-dim);
    line-height: 1.7;
    max-height: 200px;
    overflow-y: auto;
  }

  .log-line { white-space: nowrap; }
  .log-line.done { color: var(--green); }
  .log-line.error { color: var(--red); }

  .download-btn {
    display: none;
    margin-top: 16px;
    width: 100%;
    background: var(--green);
    font-size: 15px;
    padding: 14px;
    text-align: center;
  }

  .download-btn.visible { display: block; }

  .footer {
    text-align: center;
    margin-top: 32px;
    font-size: 13px;
    color: #444;
  }
</style>
</head>
<body>
<div class="container">
  <h1>Framer Export</h1>
  <p class="subtitle">Paste a Framer site URL. Get a self-hosted HTML zip.</p>

  <div class="input-group">
    <input type="text" id="url" placeholder="https://yoursite.framer.website" autofocus>
    <button id="exportBtn" onclick="startExport()">Export</button>
  </div>

  <div class="options">
    <label class="option">
      <input type="checkbox" id="stripAnalytics" checked>
      Strip analytics
    </label>
    <label class="option">
      <input type="checkbox" id="singlePage">
      Single page only
    </label>
    <div class="page-limit">
      <span>Max pages</span>
      <select id="maxPages">
        <option value="10">10</option>
        <option value="50">50</option>
        <option value="100">100</option>
        <option value="300" selected>300</option>
      </select>
    </div>
  </div>

  <div class="status-card" id="statusCard">
    <div class="status-header">
      <div class="spinner" id="spinner"></div>
      <div class="status-title" id="statusTitle">Starting export...</div>
    </div>
    <div class="progress-bar"><div class="progress-fill" id="progressFill"></div></div>
    <div class="log" id="log"></div>
  </div>

  <button class="download-btn" id="downloadBtn" onclick="downloadZip()">Download ZIP</button>

  <div class="footer">Animations, fonts, images &mdash; all included. Deploy anywhere.</div>
</div>

<script>
let currentJobId = null;
let pollInterval = null;

function startExport() {
  const url = document.getElementById('url').value.trim();
  if (!url) return;

  const btn = document.getElementById('exportBtn');
  btn.disabled = true;
  btn.textContent = 'Exporting...';

  document.getElementById('statusCard').classList.add('visible');
  document.getElementById('downloadBtn').classList.remove('visible');
  document.getElementById('log').innerHTML = '';
  document.getElementById('progressFill').style.width = '0%';
  document.getElementById('spinner').style.display = 'block';
  document.getElementById('statusTitle').textContent = 'Starting export...';

  const body = {
    url: url,
    max_pages: document.getElementById('singlePage').checked ? 1 : parseInt(document.getElementById('maxPages').value),
    strip_analytics: document.getElementById('stripAnalytics').checked,
  };

  fetch('/api/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  .then(r => r.json())
  .then(data => {
    currentJobId = data.job_id;
    pollInterval = setInterval(pollStatus, 1000);
  })
  .catch(err => {
    addLog('Failed to start export: ' + err, 'error');
    btn.disabled = false;
    btn.textContent = 'Export';
  });
}

function pollStatus() {
  if (!currentJobId) return;
  fetch('/api/status/' + currentJobId)
  .then(r => r.json())
  .then(data => {
    document.getElementById('statusTitle').textContent = data.stage || 'Working...';
    document.getElementById('progressFill').style.width = (data.progress || 0) + '%';

    const logEl = document.getElementById('log');
    logEl.innerHTML = '';
    (data.log || []).forEach(line => {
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
      document.getElementById('exportBtn').disabled = false;
      document.getElementById('exportBtn').textContent = 'Export';
      addLog('Ready to download (' + data.pages + ' pages, ' + data.assets + ' assets)', 'done');
    } else if (data.status === 'error') {
      clearInterval(pollInterval);
      document.getElementById('spinner').style.display = 'none';
      document.getElementById('statusTitle').textContent = 'Export failed';
      document.getElementById('exportBtn').disabled = false;
      document.getElementById('exportBtn').textContent = 'Export';
      addLog(data.error || 'Unknown error', 'error');
    }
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
  if (currentJobId) {
    window.location.href = '/api/download/' + currentJobId;
  }
}

document.getElementById('url').addEventListener('keydown', e => {
  if (e.key === 'Enter') startExport();
});
</script>
</body>
</html>
"""


def run_export(job_id, url, max_pages, strip_analytics):
    job = jobs[job_id]
    job["log"] = []
    job["stage"] = "Initializing..."
    job["progress"] = 5

    output_dir = EXPORT_DIR / job_id

    try:
        if not url.startswith("http"):
            url = f"https://{url}"

        exporter = FramerExporter(
            url=url,
            output_dir=str(output_dir),
            max_pages=max_pages,
            workers=10,
        )
        exporter.strip_analytics = strip_analytics

        job["stage"] = "Fetching homepage..."
        job["progress"] = 10
        homepage_html = exporter._fetch_page("/")
        if not homepage_html:
            job["status"] = "error"
            job["error"] = "Could not fetch homepage. Is the URL correct?"
            return

        job["stage"] = "Discovering pages..."
        job["progress"] = 20
        exporter._discover_pages(homepage_html)
        job["log"].append(f"Found {len(exporter.discovered_pages)} pages")

        job["stage"] = "Downloading pages..."
        job["progress"] = 30
        exporter._download_all_pages()
        job["log"].append(f"Downloaded {len(exporter.page_htmls)} pages")

        job["stage"] = "Downloading assets (from HTML)..."
        job["progress"] = 40
        exporter._collect_and_download_assets()
        job["log"].append(f"Downloaded {len(exporter.downloaded_assets)} assets from HTML")

        job["stage"] = "Downloading assets (from JS/CSS)..."
        job["progress"] = 55
        exporter._scan_downloaded_assets_for_more()
        job["log"].append(f"Total assets: {len(exporter.downloaded_assets)}")
        if exporter.failed_downloads:
            job["log"].append(f"Skipped {len(exporter.failed_downloads)} unreachable")

        job["stage"] = "Rewriting URLs in HTML..."
        job["progress"] = 70
        exporter._rewrite_all_urls()

        job["stage"] = "Rewriting URLs in JS/CSS..."
        job["progress"] = 82
        exporter._rewrite_all_asset_files()

        job["stage"] = "Creating ZIP..."
        job["progress"] = 92
        zip_path = exporter._create_zip()

        job["status"] = "done"
        job["progress"] = 100
        job["zip_path"] = str(zip_path)
        job["pages"] = len(exporter.page_htmls)
        job["assets"] = len(exporter.downloaded_assets)
        job["log"].append("Done!")

    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/export", methods=["POST"])
def api_export():
    data = request.json
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "URL required"}), 400

    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {
        "status": "running",
        "stage": "Starting...",
        "progress": 0,
        "log": [],
        "url": url,
    }

    thread = threading.Thread(
        target=run_export,
        args=(job_id, url, data.get("max_pages", 300), data.get("strip_analytics", True)),
        daemon=True,
    )
    thread.start()

    return jsonify({"job_id": job_id})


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
