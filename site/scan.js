/* SourceLint In-Browser Scanner (Pyodide WebAssembly)
 * 100% local execution: file bytes are written only to Pyodide's in-memory
 * virtual filesystem and wiped immediately after scanning or on Clear All Data.
 */
(function () {
  "use strict";

  var PYODIDE_INDEX = "https://cdn.jsdelivr.net/pyodide/v0.27.5/full/";
  var PYODIDE_SCRIPT = PYODIDE_INDEX + "pyodide.js";
  var SUPPORTED_EXTS = [".xlsx", ".xlsm", ".xls", ".csv", ".tsv"];

  function tr(key, vars) {
    return window.SourceLintI18n ? window.SourceLintI18n.t(key, vars) : key;
  }

  // DOM references
  var engineDot = document.getElementById("engine-dot");
  var engineStatus = document.getElementById("engine-status");
  var loadEngineBtn = document.getElementById("load-engine-btn");
  var dropzone = document.getElementById("dropzone");
  var fileInput = document.getElementById("file-input");
  var browseBtn = document.getElementById("browse-btn");
  var controlsPanel = document.getElementById("controls-panel");
  var fileCountEl = document.getElementById("file-count");
  var fileListEl = document.getElementById("file-list");
  var redactToggle = document.getElementById("redact-toggle");
  var runScanBtn = document.getElementById("run-scan-btn");
  var clearBtn = document.getElementById("clear-btn");
  var errorBanner = document.getElementById("error-banner");

  var reportSection = document.getElementById("report-section");
  var reportTiming = document.getElementById("report-timing");
  var reportMeta = document.getElementById("report-meta");
  var kpiHigh = document.getElementById("kpi-high");
  var kpiWarn = document.getElementById("kpi-warn");
  var kpiInfo = document.getElementById("kpi-info");
  var kpiClean = document.getElementById("kpi-clean");
  var findingsContainer = document.getElementById("findings-container");
  var cleanFilesContainer = document.getElementById("clean-files-container");
  var warningsContainer = document.getElementById("warnings-container");
  var dlMdBtn = document.getElementById("dl-md-btn");
  var dlHtmlBtn = document.getElementById("dl-html-btn");
  var dlJsonBtn = document.getElementById("dl-json-btn");

  // Local state (in-memory only)
  var selectedFiles = new Map(); // safeName -> File
  var pyodideInstance = null;
  var engineLoadingPromise = null;
  var engineStatusKey = "scan.engine.idle";
  var engineStatusVars = null;
  var engineBtnKey = "scan.engine.btn";
  var lastReports = null; // { markdown, html, json }
  var lastPayload = null;
  var hasCachedResult = false;
  var isScanning = false;

  // Python bridge executed inside Pyodide WebAssembly
  var PYTHON_BRIDGE = [
    "import json, shutil",
    "from pathlib import Path",
    "from sourcelint import __version__, scan",
    "from sourcelint.models import Severity",
    "from sourcelint.report import render_html, render_json, render_markdown",
    "",
    "_LAST_RESULT = None",
    "",
    "def _serialize_result(result, redact=True):",
    "    show_values = not bool(redact)",
    "    md_text = render_markdown(result, show_values=show_values)",
    "    html_text = render_html(result, show_values=show_values)",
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
    "        'redact': bool(redact),",
    "        'reports': {'markdown': md_text, 'html': html_text, 'json': json_text},",
    "    }, default=str)",
    "",
    "def _sl_run_scan(scan_dir, redact=True):",
    "    global _LAST_RESULT",
    "    try:",
    "        res = scan(scan_dir)",
    "        _LAST_RESULT = res",
    "        return _serialize_result(res, redact=redact)",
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

  function setStatus(state, key, vars) {
    engineDot.className = "status-dot status-" + state;
    engineStatusKey = key;
    engineStatusVars = vars || null;
    engineStatus.textContent = tr(key, vars);
  }

  function setEngineBtn(key, disabled) {
    engineBtnKey = key;
    loadEngineBtn.textContent = tr(key);
    loadEngineBtn.disabled = disabled;
  }

  function showError(msg) {
    if (!msg) {
      errorBanner.hidden = true;
      errorBanner.textContent = "";
      return;
    }
    errorBanner.textContent = msg;
    errorBanner.hidden = false;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function hasSupportedExt(name) {
    var lower = name.toLowerCase();
    return SUPPORTED_EXTS.some(function (ext) {
      return lower.endsWith(ext);
    });
  }

  function sanitizeFilename(name) {
    return name.replace(/[^a-zA-Z0-9._\- ()]/g, "_").replace(/^\.+/, "_") || "file.csv";
  }

  function loadScriptOnce(src) {
    return new Promise(function (resolve, reject) {
      if (typeof window.loadPyodide === "function") {
        resolve();
        return;
      }
      var existing = document.querySelector('script[data-pyodide="true"]');
      if (existing) {
        existing.addEventListener("load", resolve, { once: true });
        existing.addEventListener("error", function () {
          reject(new Error("Failed to load Pyodide runtime script."));
        }, { once: true });
        return;
      }
      var s = document.createElement("script");
      s.src = src;
      s.async = true;
      s.setAttribute("data-pyodide", "true");
      s.onload = resolve;
      s.onerror = function () {
        reject(new Error("Failed to load Pyodide runtime from CDN."));
      };
      document.head.appendChild(s);
    });
  }

  async function ensureEngine() {
    if (pyodideInstance) return pyodideInstance;
    if (engineLoadingPromise) return engineLoadingPromise;

    engineLoadingPromise = (async function () {
      showError("");
      setEngineBtn("scan.engine.loading_btn", true);
      setStatus("loading", "scan.engine.loading_wasm");

      try {
        await loadScriptOnce(PYODIDE_SCRIPT);
        var pyodide = await window.loadPyodide({ indexURL: PYODIDE_INDEX });

        setStatus("loading", "scan.engine.loading_pkgs");
        await pyodide.loadPackage(["numpy", "scipy", "micropip"]);

        setStatus("loading", "scan.engine.loading_sl");
        var manifestResp = await fetch("./assets/manifest.json", { cache: "no-cache" });
        if (!manifestResp.ok) {
          throw new Error("Could not load ./assets/manifest.json (" + manifestResp.status + ")");
        }
        var manifest = await manifestResp.json();
        var wheelUrl = new URL("./assets/wheels/" + manifest.wheel, window.location.href).href;

        var micropip = pyodide.pyimport("micropip");
        await micropip.install(["openpyxl", "xlrd"]);
        await micropip.install(wheelUrl, { deps: false });
        micropip.destroy();

        pyodide.runPython(PYTHON_BRIDGE);
        pyodideInstance = pyodide;

        setStatus("ready", "scan.engine.ready", { version: manifest.version });
        setEngineBtn("scan.engine.ready_btn", true);
        return pyodide;
      } catch (err) {
        engineLoadingPromise = null;
        setEngineBtn("scan.engine.retry_btn", false);
        setStatus("error", "scan.engine.error");
        showError(tr("scan.engine.err_detail", { msg: err && err.message ? err.message : String(err) }));
        throw err;
      }
    })();

    return engineLoadingPromise;
  }

  function renderFileList() {
    fileListEl.innerHTML = "";
    fileCountEl.textContent = String(selectedFiles.size);
    controlsPanel.hidden = selectedFiles.size === 0;
    runScanBtn.disabled = selectedFiles.size === 0 || isScanning;

    selectedFiles.forEach(function (file, name) {
      var li = document.createElement("li");
      li.className = "file-chip";

      var info = document.createElement("span");
      info.className = "file-chip-name";
      info.textContent = name + " (" + formatBytes(file.size) + ")";

      var rm = document.createElement("button");
      rm.type = "button";
      rm.className = "file-chip-remove";
      rm.setAttribute("aria-label", "Remove " + name);
      rm.textContent = "×";
      rm.addEventListener("click", function () {
        selectedFiles.delete(name);
        renderFileList();
      });

      li.appendChild(info);
      li.appendChild(rm);
      fileListEl.appendChild(li);
    });
  }

  function addFiles(fileList) {
    showError("");
    var skipped = [];
    Array.from(fileList || []).forEach(function (file) {
      if (!hasSupportedExt(file.name)) {
        skipped.push(file.name);
        return;
      }
      var safe = sanitizeFilename(file.name);
      selectedFiles.set(safe, file);
    });
    if (skipped.length > 0) {
      showError(tr("scan.err.skipped", { files: skipped.join(", ") }));
    }
    renderFileList();
    if (selectedFiles.size > 0 && !pyodideInstance && !engineLoadingPromise) {
      ensureEngine().catch(function () {});
    }
  }

  function formatEvidenceValue(v) {
    if (typeof v === "number") return Number(v).toPrecision(6).replace(/\.?0+$/, "");
    if (Array.isArray(v)) return "[" + v.map(formatEvidenceValue).join(", ") + "]";
    return String(v);
  }

  function renderResults(payload) {
    lastPayload = payload;
    lastReports = payload.reports;
    hasCachedResult = true;
    reportSection.hidden = false;

    reportTiming.textContent = tr("scan.report.timing", {
      version: payload.version,
      duration: payload.duration_s.toFixed(2),
    });

    reportMeta.innerHTML =
      "<span>" +
      tr("scan.meta.scanned", {
        files: payload.files.length,
        sheets: payload.n_sheets,
        cols: payload.n_numeric_columns,
      }) +
      "</span><span>" +
      tr("scan.meta.raw") +
      (payload.redact
        ? '<span class="redacted-tag">' + escapeHtml(tr("scan.meta.redacted")) + "</span>"
        : '<span class="pill pill-warn">' + escapeHtml(tr("scan.meta.shown")) + "</span>") +
      "</span>";

    kpiHigh.textContent = String(payload.counts.high || 0);
    kpiWarn.textContent = String(payload.counts.warn || 0);
    kpiInfo.textContent = String(payload.counts.info || 0);
    kpiClean.textContent = payload.clean_files.length + " / " + payload.files.length;

    if (!payload.findings || payload.findings.length === 0) {
      findingsContainer.innerHTML =
        '<div class="clean-file-banner">' +
        '<span class="pill pill-ok">CLEAN</span>' +
        "<span>" + escapeHtml(tr("scan.clean.all")) + "</span>" +
        "</div>";
    } else {
      var relLabel = escapeHtml(tr("scan.related"));
      var valLabel = escapeHtml(tr("scan.values"));
      var rowsHtml = payload.findings
        .map(function (f) {
          var sev = (f.severity || "info").toLowerCase();
          var sevClass = sev === "high" ? "pill-high" : sev === "warn" ? "pill-warn" : "pill-info";
          var summaryHtml = escapeHtml(f.message);
          if (f.related_texts && f.related_texts.length > 0) {
            f.related_texts.forEach(function (rel) {
              summaryHtml += "<br><strong>" + relLabel + "</strong> " + escapeHtml(rel);
            });
          }
          if (!payload.redact && f.evidence && typeof f.evidence === "object") {
            var pairs = Object.keys(f.evidence).map(function (k) {
              return k + "=" + formatEvidenceValue(f.evidence[k]);
            });
            if (pairs.length > 0) {
              summaryHtml +=
                "<br><strong>" + valLabel + "</strong> <code>" + escapeHtml(pairs.join(", ")) + "</code>";
            }
          }
          return (
            "<tr>" +
            '<td><span class="rule-id">[' + escapeHtml(f.rule_id) + "]</span></td>" +
            '<td><span class="pill ' + sevClass + '">' + escapeHtml(sev.toUpperCase()) + "</span></td>" +
            "<td><code>" + escapeHtml(f.location_text) + "</code></td>" +
            "<td>" + summaryHtml + "</td>" +
            "<td>" + escapeHtml(f.recommendation) + "</td>" +
            "</tr>"
          );
        })
        .join("");

      findingsContainer.innerHTML =
        '<div class="table-wrap"><table class="data-table">' +
        "<thead><tr>" +
        "<th>" + escapeHtml(tr("tbl.rule")) + "</th>" +
        "<th>" + escapeHtml(tr("tbl.sev")) + "</th>" +
        "<th>" + tr("tbl.loc") + "</th>" +
        "<th>" + escapeHtml(tr("tbl.summary")) + "</th>" +
        "<th>" + escapeHtml(tr("tbl.action")) + "</th>" +
        "</tr></thead>" +
        "<tbody>" + rowsHtml + "</tbody>" +
        "</table></div>";
    }

    if (payload.clean_files.length > 0 && payload.findings.length > 0) {
      cleanFilesContainer.innerHTML =
        '<div class="clean-file-banner">' +
        '<span class="pill pill-ok">CLEAN</span>' +
        "<span>" +
        escapeHtml(tr("scan.clean.some")) +
        payload.clean_files
          .map(function (fn) {
            return "<code>" + escapeHtml(fn) + "</code>";
          })
          .join(", ") +
        "</span></div>";
    } else {
      cleanFilesContainer.innerHTML = "";
    }

    if (payload.warnings && payload.warnings.length > 0) {
      warningsContainer.innerHTML =
        '<div class="warnings-box"><strong>' +
        escapeHtml(tr("scan.warnings")) +
        "</strong><ul>" +
        payload.warnings
          .map(function (w) {
            return "<li>" + escapeHtml(w) + "</li>";
          })
          .join("") +
        "</ul></div>";
    } else {
      warningsContainer.innerHTML = "";
    }
  }

  async function runScan() {
    if (selectedFiles.size === 0) return;
    showError("");
    isScanning = true;
    runScanBtn.disabled = true;
    runScanBtn.textContent = tr("scan.running");

    try {
      var pyodide = await ensureEngine();
      var scanDir = "/tmp/sourcelint_scan";
      pyodide.runPython(
        "import shutil, os; shutil.rmtree('/tmp/sourcelint_scan', ignore_errors=True); os.makedirs('/tmp/sourcelint_scan', exist_ok=True)"
      );

      var entries = Array.from(selectedFiles.entries());
      for (var i = 0; i < entries.length; i++) {
        var name = entries[i][0];
        var file = entries[i][1];
        var buf = await file.arrayBuffer();
        pyodide.FS.writeFile(scanDir + "/" + name, new Uint8Array(buf));
      }

      var runFn = pyodide.globals.get("_sl_run_scan");
      var rawJson = runFn(scanDir, redactToggle.checked);
      runFn.destroy();

      var payload = JSON.parse(rawJson);
      renderResults(payload);
    } catch (err) {
      showError(tr("scan.err.failed", { msg: err && err.message ? err.message : String(err) }));
    } finally {
      isScanning = false;
      runScanBtn.disabled = selectedFiles.size === 0;
      runScanBtn.textContent = tr("scan.run");
    }
  }

  function downloadBlob(content, filename, mimeType) {
    var blob = new Blob([content], { type: mimeType });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 1000);
  }

  function clearAllData() {
    selectedFiles.clear();
    fileInput.value = "";
    lastReports = null;
    lastPayload = null;
    hasCachedResult = false;
    reportSection.hidden = true;
    findingsContainer.innerHTML = "";
    cleanFilesContainer.innerHTML = "";
    warningsContainer.innerHTML = "";
    showError("");
    renderFileList();
    if (pyodideInstance) {
      try {
        pyodideInstance.runPython("_sl_clear_state()");
      } catch (_err) {
        // Ignore cleanup errors
      }
    }
  }

  // Re-translate dynamic text when language toggles
  if (window.SourceLintI18n) {
    window.SourceLintI18n.onChange(function () {
      engineStatus.textContent = tr(engineStatusKey, engineStatusVars);
      loadEngineBtn.textContent = tr(engineBtnKey);
      runScanBtn.textContent = tr(isScanning ? "scan.running" : "scan.run");
      if (lastPayload) {
        renderResults(lastPayload);
      }
    });
  }

  // Event wiring
  loadEngineBtn.addEventListener("click", function () {
    ensureEngine().catch(function () {});
  });

  browseBtn.addEventListener("click", function (e) {
    e.stopPropagation();
    fileInput.click();
  });

  dropzone.addEventListener("click", function () {
    fileInput.click();
  });

  dropzone.addEventListener("keydown", function (e) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  dropzone.addEventListener("dragover", function (e) {
    e.preventDefault();
    dropzone.classList.add("is-dragover");
  });

  dropzone.addEventListener("dragleave", function () {
    dropzone.classList.remove("is-dragover");
  });

  dropzone.addEventListener("drop", function (e) {
    e.preventDefault();
    dropzone.classList.remove("is-dragover");
    if (e.dataTransfer && e.dataTransfer.files) {
      addFiles(e.dataTransfer.files);
    }
  });

  fileInput.addEventListener("change", function () {
    if (fileInput.files && fileInput.files.length > 0) {
      addFiles(fileInput.files);
      fileInput.value = "";
    }
  });

  runScanBtn.addEventListener("click", function () {
    runScan();
  });

  clearBtn.addEventListener("click", function () {
    clearAllData();
  });

  redactToggle.addEventListener("change", function () {
    if (pyodideInstance && hasCachedResult) {
      try {
        var rerender = pyodideInstance.globals.get("_sl_rerender");
        var rawJson = rerender(redactToggle.checked);
        rerender.destroy();
        if (rawJson) {
          renderResults(JSON.parse(rawJson));
        }
      } catch (_err) {
        // Fallback: next scan will pick up the toggle
      }
    }
  });

  dlMdBtn.addEventListener("click", function () {
    if (lastReports) {
      downloadBlob(lastReports.markdown, "sourcelint_report.md", "text/markdown;charset=utf-8");
    }
  });

  dlHtmlBtn.addEventListener("click", function () {
    if (lastReports) {
      downloadBlob(lastReports.html, "sourcelint_report.html", "text/html;charset=utf-8");
    }
  });

  dlJsonBtn.addEventListener("click", function () {
    if (lastReports) {
      downloadBlob(lastReports.json, "sourcelint_report.json", "application/json;charset=utf-8");
    }
  });
})();
