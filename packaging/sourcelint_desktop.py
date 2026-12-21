"""Standalone offline desktop launcher for SourceLint (.exe / .dmg).

* When invoked with CLI arguments (e.g. ``sourcelint scan data.xlsx``),
  delegates directly to :func:`sourcelint.cli.main`.
* When double-clicked with no arguments, launches a local-only HTTP server
  on ``127.0.0.1`` and opens a zero-upload drag-and-drop scanner UI in the
  user's default browser, running the native Python engine directly (no
  Pyodide download, 100% offline, 5-10x faster than WebAssembly).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from sourcelint import __version__, scan
from sourcelint.cli import main as cli_main
from sourcelint.detectors.prng import expand_date_seeds
from sourcelint.models import Severity
from sourcelint.presets import build_preset_checklist
from sourcelint.report import render_html, render_json, render_markdown, render_pdf
from sourcelint.scanner import ScanConfig

_LAST_RESULT = None
_LOCK = threading.Lock()

_DESKTOP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SourceLint Desktop v__VERSION__ — 100% Offline QA</title>
<style>
  body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;margin:0;background:#f8fafc;color:#0f172a;line-height:1.5}
  header{background:#0f172a;color:#fff;padding:.9rem 1.5rem;display:flex;justify-content:space-between;align-items:center}
  header h1{margin:0;font-size:1.1rem;font-weight:700}
  header span{font-size:.82rem;color:#94a3b8}
  main{max-width:1040px;margin:1.5rem auto;padding:0 1rem 3rem}
  .card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:1.25rem;margin-bottom:1.25rem;box-shadow:0 1px 3px rgba(15,23,42,.04)}
  .drop{border:2px dashed #94a3b8;border-radius:8px;padding:2rem 1rem;text-align:center;cursor:pointer;background:#f8fafc}
  .drop.over{border-color:#2563eb;background:#eff6ff}
  .row{display:flex;flex-wrap:wrap;gap:.75rem 1.25rem;align-items:center;margin-top:1rem}
  select,input{padding:.4rem .55rem;border:1px solid #cbd5e1;border-radius:6px;font-size:.88rem}
  .btn{background:#1d4ed8;color:#fff;border:none;border-radius:6px;padding:.5rem 1.1rem;font-size:.9rem;font-weight:600;cursor:pointer}
  .btn:disabled{opacity:.5;cursor:not-allowed}
  .btn-sec{background:#fff;color:#0f172a;border:1px solid #cbd5e1}
  .kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:.75rem;margin-bottom:1rem}
  .kpi{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:.7rem .9rem}
  .kpi b{font-size:1.3rem;display:block}
  iframe{width:100%;min-height:640px;border:1px solid #e2e8f0;border-radius:8px;background:#fff}
  .status{font-size:.88rem;color:#334155;margin-top:.6rem}
</style>
</head>
<body>
<header>
  <h1>SourceLint Desktop v__VERSION__</h1>
  <span>100% Local Native Engine &middot; Zero Network &middot; Zero Upload</span>
</header>
<main>
  <div class="card">
    <div id="drop" class="drop">
      <input id="files" type="file" multiple accept=".xlsx,.xlsm,.xls,.csv,.tsv,.pzfx,.ods,.zip" hidden>
      <strong>Drop Source Data files here or click to browse</strong>
      <div style="font-size:.84rem;color:#64748b;margin-top:.35rem">
        Supports .xlsx, .xlsm, .xls, .csv, .tsv, .pzfx (GraphPad Prism), .ods, .zip
      </div>
    </div>
    <div id="flist" style="margin-top:.7rem;font-size:.85rem;color:#334155"></div>
    <div class="row">
      <label>Preset:
        <select id="preset">
          <option value="">Standard QA</option>
          <option value="nature">Nature Portfolio</option>
          <option value="science">Science Family</option>
          <option value="cell">Cell Press</option>
          <option value="elife">eLife</option>
        </select>
      </label>
      <label>SPRITE scale: <input id="smin" type="number" style="width:62px" placeholder="min"> &ndash; <input id="smax" type="number" style="width:62px" placeholder="max"></label>
      <label>Date seeds: <input id="dates" type="text" style="width:120px" placeholder="2024-2026"></label>
      <label><input id="redact" type="checkbox" checked> Redact raw values</label>
      <button id="run" class="btn" disabled>Run Local Scan</button>
    </div>
    <div id="status" class="status"></div>
  </div>
  <div id="out" class="card" hidden>
    <div class="kpis">
      <div class="kpi">HIGH <b id="k-high" style="color:#b91c1c">0</b></div>
      <div class="kpi">WARN <b id="k-warn" style="color:#b45309">0</b></div>
      <div class="kpi">INFO <b id="k-info" style="color:#475569">0</b></div>
      <div class="kpi">Duration <b id="k-dur" style="color:#047857">0s</b></div>
    </div>
    <div class="row" style="margin:0 0 .9rem">
      <a class="btn" href="/download?fmt=pdf">Download PDF</a>
      <a class="btn btn-sec" href="/download?fmt=html">Download HTML</a>
      <a class="btn btn-sec" href="/download?fmt=md">Download Markdown</a>
      <a class="btn btn-sec" href="/download?fmt=json">Download JSON</a>
    </div>
    <iframe id="frame"></iframe>
  </div>
</main>
<script>
const drop = document.getElementById('drop'), inp = document.getElementById('files');
const flist = document.getElementById('flist'), runBtn = document.getElementById('run');
const statusEl = document.getElementById('status'), outEl = document.getElementById('out');
let chosen = [];
function updateList() {
  flist.textContent = chosen.length ? 'Selected: ' + chosen.map(f => f.name).join(', ') : '';
  runBtn.disabled = chosen.length === 0;
}
drop.onclick = () => inp.click();
inp.onchange = () => { chosen = Array.from(inp.files || []); updateList(); };
drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); chosen = Array.from(e.dataTransfer.files || []); updateList(); };
runBtn.onclick = async () => {
  runBtn.disabled = true; statusEl.textContent = 'Scanning locally with native Python engine...';
  try {
    const filesPayload = [];
    for (const f of chosen) {
      const buf = await f.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = '';
      for (let i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
      filesPayload.push({ name: f.name, b64: btoa(bin) });
    }
    const resp = await fetch('/api/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        files: filesPayload,
        preset: document.getElementById('preset').value,
        scale_min: document.getElementById('smin').value,
        scale_max: document.getElementById('smax').value,
        date_seeds: document.getElementById('dates').value,
        redact: document.getElementById('redact').checked,
      }),
    });
    const data = await resp.json();
    if (!resp.ok || data.error) throw new Error(data.error || ('HTTP ' + resp.status));
    document.getElementById('k-high').textContent = data.counts.high;
    document.getElementById('k-warn').textContent = data.counts.warn;
    document.getElementById('k-info').textContent = data.counts.info;
    document.getElementById('k-dur').textContent = data.duration_s + ' s';
    document.getElementById('frame').srcdoc = data.html;
    outEl.hidden = false;
    statusEl.textContent = 'Scan complete (' + data.duration_s + ' s).';
  } catch (err) {
    statusEl.textContent = 'Error: ' + err.message;
  } finally {
    runBtn.disabled = chosen.length === 0;
  }
};
</script>
</body>
</html>
""".replace("__VERSION__", __version__)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        return  # keep console clean

    def _send(self, code: int, body: bytes, ctype: str, filename: str | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(HTTPStatus.OK, _DESKTOP_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/download":
            with _LOCK:
                res = _LAST_RESULT
            if res is None:
                self._send(HTTPStatus.NOT_FOUND, b"No scan result yet", "text/plain")
                return
            fmt = dict(p.split("=", 1) for p in parsed.query.split("&") if "=" in p).get("fmt", "html")
            if fmt == "pdf":
                self._send(HTTPStatus.OK, render_pdf(res), "application/pdf", "sourcelint_report.pdf")
            elif fmt == "md":
                self._send(HTTPStatus.OK, render_markdown(res).encode("utf-8"), "text/markdown; charset=utf-8", "sourcelint_report.md")
            elif fmt == "json":
                self._send(HTTPStatus.OK, render_json(res).encode("utf-8"), "application/json; charset=utf-8", "sourcelint_report.json")
            else:
                self._send(HTTPStatus.OK, render_html(res).encode("utf-8"), "text/html; charset=utf-8", "sourcelint_report.html")
            return
        self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        global _LAST_RESULT
        if self.path != "/api/scan":
            self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
            return
        import base64

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
            files = payload.get("files") or []
            if not files:
                raise ValueError("no files uploaded")
            tmp = Path(tempfile.mkdtemp(prefix="sourcelint_desktop_"))
            try:
                for idx, entry in enumerate(files):
                    safe = Path(str(entry.get("name", f"file_{idx}.csv"))).name
                    (tmp / safe).write_bytes(base64.b64decode(entry["b64"]))
                smin = int(payload["scale_min"]) if str(payload.get("scale_min", "")).strip() else None
                smax = int(payload["scale_max"]) if str(payload.get("scale_max", "")).strip() else None
                dspec = str(payload.get("date_seeds", "")).strip()
                cfg = ScanConfig(
                    preset=payload.get("preset") or None,
                    scale_min=smin,
                    scale_max=smax,
                    date_seeds=expand_date_seeds(dspec) if dspec else (),
                )
                res = scan(tmp, cfg)
                if len(res.files) == 1:
                    res.target = res.files[0]
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

            show_vals = not bool(payload.get("redact", True))
            with _LOCK:
                _LAST_RESULT = res
            counts = {s.value: sum(f.severity is s for f in res.findings)
                      for s in (Severity.HIGH, Severity.WARN, Severity.INFO)}
            out = {
                "counts": counts,
                "duration_s": round(res.duration_s, 2),
                "html": render_html(res, show_values=show_vals, web=True),
            }
            if cfg.preset:
                p_obj, items = build_preset_checklist(cfg.preset, res.findings)
                out["preset"] = {"name": p_obj.name, "checklist": [c.to_dict() for c in items]}
            self._send(HTTPStatus.OK, json.dumps(out).encode("utf-8"), "application/json")
        except Exception as exc:  # noqa: BLE001
            self._send(HTTPStatus.BAD_REQUEST, json.dumps({"error": str(exc)}).encode("utf-8"), "application/json")


def launch_desktop() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    print(f"SourceLint Desktop v{__version__} running locally at {url}")
    print("Close this window or press Ctrl+C to stop.")
    threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main() -> int:
    if len(sys.argv) > 1:
        return cli_main(sys.argv[1:])
    return launch_desktop()


if __name__ == "__main__":
    raise SystemExit(main())
