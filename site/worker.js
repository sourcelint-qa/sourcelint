/* SourceLint Web Worker: runs Pyodide WebAssembly off the main UI thread
 * so scanning large Excel/CSV files never freezes the browser tab.
 * 100% local execution: file bytes stay strictly inside Worker memory.
 */
"use strict";

var PYODIDE_INDEX = "https://cdn.jsdelivr.net/pyodide/v0.27.5/full/";
var PYODIDE_SCRIPT = PYODIDE_INDEX + "pyodide.js";

var pyodideInstance = null;
var initPromise = null;
var installedVersion = null;

var PYTHON_BRIDGE = [
  "import json, os, shutil",
  "from pathlib import Path",
  "from sourcelint import __version__, scan",
  "from sourcelint.detectors.prng import expand_date_seeds",
  "from sourcelint.models import Severity",
  "from sourcelint.presets import build_preset_checklist",
  "from sourcelint.report import render_html, render_json, render_markdown",
  "from sourcelint.scanner import ScanConfig",
  "",
  "_LAST_RESULT = None",
  "",
  "def _serialize_result(result, redact=True):",
  "    show_values = not bool(redact)",
  "    md_text = render_markdown(result, show_values=show_values, web=True)",
  "    html_text = render_html(result, show_values=show_values, web=True)",
  "    json_text = render_json(result, show_values=show_values)",
  "    counts = {'high': 0, 'warn': 0, 'info': 0}",
  "    flagged_files = set()",
  "    for f in result.findings:",
  "        counts[f.severity.value] = counts.get(f.severity.value, 0) + 1",
  "        if f.severity is not Severity.INFO:",
  "            flagged_files.add(f.location.file)",
  "    clean_files = [fn for fn in result.files if fn not in flagged_files]",
  "    findings_out = []",
  "    for f in result.findings:",
  "        item = f.to_dict(include_evidence=show_values)",
  "        item['location_text'] = f.location.describe()",
  "        item['related_texts'] = [r.describe() for r in f.related]",
  "        findings_out.append(item)",
  "    preset_payload = None",
  "    if result.config.preset:",
  "        p_obj, p_items = build_preset_checklist(result.config.preset, result.findings)",
  "        preset_payload = {",
  "            'key': p_obj.key,",
  "            'name': p_obj.name,",
  "            'checklist_note': p_obj.checklist_note,",
  "            'checklist': [c.to_dict() for c in p_items],",
  "        }",
  "    return json.dumps({",
  "        'version': __version__,",
  "        'duration_s': round(result.duration_s, 3),",
  "        'files': result.files,",
  "        'clean_files': clean_files,",
  "        'n_sheets': result.n_sheets,",
  "        'n_columns': result.n_columns,",
  "        'n_numeric_columns': result.n_numeric_columns,",
  "        'counts': counts,",
  "        'findings': findings_out,",
  "        'warnings': result.warnings,",
  "        'preset': preset_payload,",
  "        'redact': bool(redact),",
  "        'reports': {'markdown': md_text, 'html': html_text, 'json': json_text},",
  "    }, default=str)",
  "",
  "def _sl_prepare_dir(scan_dir):",
  "    shutil.rmtree(scan_dir, ignore_errors=True)",
  "    os.makedirs(scan_dir, exist_ok=True)",
  "",
  "def _sl_run_scan(scan_dir, redact=True, preset='', scale_min=None, scale_max=None, date_seeds='', on_progress=None):",
  "    global _LAST_RESULT",
  "    def _emit(frac, stage, info=None):",
  "        if on_progress is None:",
  "            return",
  "        info = info or {}",
  "        try:",
  "            on_progress(float(frac), str(stage), int(info.get('current') or 0),",
  "                        int(info.get('total') or 0), str(info.get('name') or ''))",
  "        except Exception:",
  "            pass",
  "    try:",
  "        s_min = int(scale_min) if scale_min not in (None, '') else None",
  "        s_max = int(scale_max) if scale_max not in (None, '') else None",
  "        d_seeds = expand_date_seeds(str(date_seeds).strip()) if str(date_seeds or '').strip() else ()",
  "        cfg = ScanConfig(preset=preset or None, scale_min=s_min, scale_max=s_max, date_seeds=d_seeds)",
  "        res = scan(scan_dir, cfg, progress=lambda f, s, i: _emit(0.95 * f, s, i))",
  "        if len(res.files) == 1:",
  "            res.target = res.files[0]",
  "        elif res.files:",
  "            res.target = f'{len(res.files)} uploaded files'",
  "        _LAST_RESULT = res",
  "        _emit(0.96, 'report')",
  "        out = _serialize_result(res, redact=redact)",
  "        _emit(1.0, 'done')",
  "        return out",
  "    finally:",
  "        shutil.rmtree(scan_dir, ignore_errors=True)",
  "",
  "def _sl_rerender(redact=True):",
  "    if _LAST_RESULT is None:",
  "        return ''",
  "    return _serialize_result(_LAST_RESULT, redact=redact)",
  "",
  "def _sl_clear_state():",
  "    global _LAST_RESULT",
  "    _LAST_RESULT = None",
  "    shutil.rmtree('/tmp/sourcelint_scan', ignore_errors=True)",
].join("\n");

function postStatus(state, key, vars) {
  self.postMessage({ type: "status", state: state, key: key, vars: vars || null });
}

async function ensurePyodide() {
  if (pyodideInstance) return pyodideInstance;
  if (initPromise) return initPromise;

  initPromise = (async function () {
    try {
      postStatus("loading", "scan.engine.loading_wasm");
      if (typeof self.loadPyodide !== "function") {
        importScripts(PYODIDE_SCRIPT);
      }
      var pyodide = await self.loadPyodide({ indexURL: PYODIDE_INDEX });

      postStatus("loading", "scan.engine.loading_pkgs");
      await pyodide.loadPackage(["numpy", "scipy", "micropip"]);

      postStatus("loading", "scan.engine.loading_sl");
      var manifestUrl = new URL("./assets/manifest.json", self.location.href).href;
      var manifestResp = await fetch(manifestUrl, { cache: "no-cache" });
      if (!manifestResp.ok) {
        throw new Error("Could not load manifest.json (" + manifestResp.status + ")");
      }
      var manifest = await manifestResp.json();
      var wheelUrl = new URL("./assets/wheels/" + manifest.wheel, self.location.href).href;

      var micropip = pyodide.pyimport("micropip");
      await micropip.install(["openpyxl", "xlrd"]);
      await micropip.install(wheelUrl, { deps: false });
      micropip.destroy();

      pyodide.runPython(PYTHON_BRIDGE);
      pyodideInstance = pyodide;
      installedVersion = manifest.version;

      postStatus("ready", "scan.engine.ready", { version: manifest.version });
      return pyodide;
    } catch (err) {
      initPromise = null;
      throw err;
    }
  })();

  return initPromise;
}

self.onmessage = async function (event) {
  var msg = event.data || {};
  var id = msg.id;

  try {
    if (msg.type === "init") {
      await ensurePyodide();
      self.postMessage({ type: "init_ok", id: id, version: installedVersion });
      return;
    }

    if (msg.type === "scan") {
      var pyodide = await ensurePyodide();
      var scanDir = "/tmp/sourcelint_scan";
      var prepFn = pyodide.globals.get("_sl_prepare_dir");
      prepFn(scanDir);
      prepFn.destroy();

      var files = msg.files || [];
      for (var i = 0; i < files.length; i++) {
        var entry = files[i];
        pyodide.FS.writeFile(scanDir + "/" + entry.name, new Uint8Array(entry.buffer));
      }

      var runFn = pyodide.globals.get("_sl_run_scan");
      var onProgress = function (frac, stage, current, total, name) {
        self.postMessage({
          type: "progress",
          id: id,
          frac: frac,
          stage: stage,
          vars: { current: current, total: total, name: name },
        });
      };
      var rawJson = runFn(
        scanDir,
        Boolean(msg.redact),
        msg.preset || "",
        msg.scaleMin !== undefined && msg.scaleMin !== null ? msg.scaleMin : null,
        msg.scaleMax !== undefined && msg.scaleMax !== null ? msg.scaleMax : null,
        msg.dateSeeds || "",
        onProgress
      );
      runFn.destroy();

      self.postMessage({ type: "scan_ok", id: id, payload: JSON.parse(rawJson) });
      return;
    }

    if (msg.type === "rerender") {
      if (!pyodideInstance) {
        self.postMessage({ type: "rerender_ok", id: id, payload: null });
        return;
      }
      var rerenderFn = pyodideInstance.globals.get("_sl_rerender");
      var raw = rerenderFn(Boolean(msg.redact));
      rerenderFn.destroy();
      self.postMessage({
        type: "rerender_ok",
        id: id,
        payload: raw ? JSON.parse(raw) : null,
      });
      return;
    }

    if (msg.type === "clear") {
      if (pyodideInstance) {
        pyodideInstance.runPython("_sl_clear_state()");
      }
      self.postMessage({ type: "clear_ok", id: id });
      return;
    }
  } catch (err) {
    self.postMessage({
      type: "error",
      id: id,
      op: msg.type,
      message: err && err.message ? err.message : String(err),
    });
  }
};
