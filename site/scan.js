/* SourceLint In-Browser Scanner UI (delegates all Pyodide WebAssembly work
 * to site/worker.js so the main browser tab stays 100% responsive).
 */
(function () {
  "use strict";

  var SUPPORTED_EXTS = [".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".pzfx", ".ods", ".zip"];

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
  var presetSelect = document.getElementById("preset-select");
  var scaleMinInput = document.getElementById("scale-min-input");
  var scaleMaxInput = document.getElementById("scale-max-input");
  var dateSeedsInput = document.getElementById("date-seeds-input");
  var redactToggle = document.getElementById("redact-toggle");
  var runScanBtn = document.getElementById("run-scan-btn");
  var clearBtn = document.getElementById("clear-btn");
  var errorBanner = document.getElementById("error-banner");
  var progressBox = document.getElementById("scan-progress");
  var progressLabel = document.getElementById("scan-progress-label");
  var progressPct = document.getElementById("scan-progress-pct");
  var progressTrack = document.getElementById("scan-progress-track");
  var progressFill = document.getElementById("scan-progress-fill");
  var progressElapsed = document.getElementById("scan-progress-elapsed");

  var reportSection = document.getElementById("report-section");
  var reportTiming = document.getElementById("report-timing");
  var reportMeta = document.getElementById("report-meta");
  var kpiHigh = document.getElementById("kpi-high");
  var kpiWarn = document.getElementById("kpi-warn");
  var kpiInfo = document.getElementById("kpi-info");
  var kpiClean = document.getElementById("kpi-clean");
  var checklistContainer = document.getElementById("checklist-container");
  var findingsContainer = document.getElementById("findings-container");
  var cleanFilesContainer = document.getElementById("clean-files-container");
  var warningsContainer = document.getElementById("warnings-container");
  var dlPdfBtn = document.getElementById("dl-pdf-btn");
  var dlMdBtn = document.getElementById("dl-md-btn");
  var dlHtmlBtn = document.getElementById("dl-html-btn");
  var dlJsonBtn = document.getElementById("dl-json-btn");

  // Local state (in-memory only)
  var selectedFiles = new Map(); // safeName -> File
  var worker = null;
  var engineReady = false;
  var engineLoadingPromise = null;
  var engineStatusKey = "scan.engine.idle";
  var engineStatusVars = null;
  var engineBtnKey = "scan.engine.btn";
  var lastReports = null;
  var lastPayload = null;
  var hasCachedResult = false;
  var isScanning = false;
  var nextReqId = 1;
  var pendingRequests = new Map(); // id -> { resolve, reject }

  // ---- Scan progress bar ------------------------------------------------
  var progressState = { frac: 0, stage: "engine", vars: null, indeterminate: true };
  var progressStart = 0;
  var progressTimer = null;

  function renderProgress() {
    if (!progressBox) return;
    var st = progressState;
    progressLabel.textContent = tr("scan.progress." + st.stage, st.vars || {});
    var pct = Math.round(st.frac * 100);
    progressBox.classList.toggle("is-indeterminate", st.indeterminate);
    progressFill.style.width = st.indeterminate ? "" : pct + "%";
    progressPct.textContent = st.indeterminate ? "" : pct + "%";
    progressTrack.setAttribute("aria-valuenow", st.indeterminate ? "0" : String(pct));
    var secs = progressStart ? Math.floor((Date.now() - progressStart) / 1000) : 0;
    progressElapsed.textContent = tr("scan.progress.elapsed", { s: secs });
  }

  function setProgress(stage, frac, vars, indeterminate) {
    progressState.stage = stage;
    progressState.vars = vars || null;
    progressState.indeterminate = Boolean(indeterminate);
    if (!indeterminate) {
      // never move backwards within a scan
      progressState.frac = Math.max(progressState.frac, Math.min(1, frac || 0));
    }
    renderProgress();
  }

  function startProgress() {
    if (!progressBox) return;
    progressState = { frac: 0, stage: "engine", vars: null, indeterminate: true };
    progressStart = Date.now();
    progressBox.hidden = false;
    renderProgress();
    if (progressTimer) window.clearInterval(progressTimer);
    progressTimer = window.setInterval(renderProgress, 1000);
  }

  function stopProgress(success) {
    if (!progressBox) return;
    if (progressTimer) {
      window.clearInterval(progressTimer);
      progressTimer = null;
    }
    if (success) {
      setProgress("done", 1, null, false);
      window.setTimeout(function () {
        if (!isScanning) progressBox.hidden = true;
      }, 1200);
    } else {
      progressBox.hidden = true;
    }
  }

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

  function ensureWorker() {
    if (worker) return worker;
    worker = new Worker("./worker.js?v=0.6.0");
    worker.onmessage = function (event) {
      var msg = event.data || {};
      if (msg.type === "status") {
        setStatus(msg.state, msg.key, msg.vars);
        return;
      }
      if (msg.type === "progress") {
        if (isScanning) setProgress(msg.stage, msg.frac, msg.vars, false);
        return;
      }
      var pending = pendingRequests.get(msg.id);
      if (!pending) return;
      pendingRequests.delete(msg.id);
      if (msg.type === "error") {
        pending.reject(new Error(msg.message || "Worker error"));
      } else {
        pending.resolve(msg);
      }
    };
    worker.onerror = function (err) {
      var message = err && err.message ? err.message : "Background worker crashed.";
      pendingRequests.forEach(function (p) {
        p.reject(new Error(message));
      });
      pendingRequests.clear();
      worker = null;
      engineReady = false;
      engineLoadingPromise = null;
      setEngineBtn("scan.engine.retry_btn", false);
      setStatus("error", "scan.engine.error");
    };
    return worker;
  }

  function postWorker(payload, transferables) {
    var w = ensureWorker();
    var id = nextReqId++;
    payload.id = id;
    return new Promise(function (resolve, reject) {
      pendingRequests.set(id, { resolve: resolve, reject: reject });
      if (transferables && transferables.length > 0) {
        w.postMessage(payload, transferables);
      } else {
        w.postMessage(payload);
      }
    });
  }

  async function ensureEngine() {
    if (engineReady && worker) return;
    if (engineLoadingPromise) return engineLoadingPromise;

    engineLoadingPromise = (async function () {
      showError("");
      setEngineBtn("scan.engine.loading_btn", true);
      setStatus("loading", "scan.engine.loading_wasm");
      try {
        await postWorker({ type: "init" });
        engineReady = true;
        setEngineBtn("scan.engine.ready_btn", true);
      } catch (err) {
        engineReady = false;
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
    if (selectedFiles.size > 0 && !engineReady && !engineLoadingPromise) {
      ensureEngine().catch(function () {});
    }
  }

  function formatEvidenceValue(v) {
    if (typeof v === "number") return Number(v).toPrecision(6).replace(/\.?0+$/, "");
    if (Array.isArray(v)) return "[" + v.map(formatEvidenceValue).join(", ") + "]";
    return String(v);
  }

  function buildFindingsTableHtml(items, redact) {
    var relLabel = escapeHtml(tr("scan.related"));
    var valLabel = escapeHtml(tr("scan.values"));
    var rowsHtml = items
      .map(function (f) {
        var sev = (f.severity || "info").toLowerCase();
        var sevClass = sev === "high" ? "pill-high" : sev === "warn" ? "pill-warn" : "pill-info";
        var summaryHtml = escapeHtml(f.message);
        if (f.related_texts && f.related_texts.length > 0) {
          f.related_texts.slice(0, 5).forEach(function (rel) {
            summaryHtml += "<br><strong>" + relLabel + "</strong> " + escapeHtml(rel);
          });
          if (f.related_texts.length > 5) {
            summaryHtml += "<br><em>(+" + (f.related_texts.length - 5) + " more)</em>";
          }
        }
        if (!redact && f.evidence && typeof f.evidence === "object") {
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

    return (
      '<div class="table-wrap"><table class="data-table">' +
      "<thead><tr>" +
      "<th>" + escapeHtml(tr("tbl.rule")) + "</th>" +
      "<th>" + escapeHtml(tr("tbl.sev")) + "</th>" +
      "<th>" + tr("tbl.loc") + "</th>" +
      "<th>" + escapeHtml(tr("tbl.summary")) + "</th>" +
      "<th>" + escapeHtml(tr("tbl.action")) + "</th>" +
      "</tr></thead>" +
      "<tbody>" + rowsHtml + "</tbody>" +
      "</table></div>"
    );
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

    if (checklistContainer) {
      if (payload.preset && payload.preset.checklist && payload.preset.checklist.length > 0) {
        var chkRows = payload.preset.checklist
          .map(function (c) {
            var pillCls =
              c.status === "PASS" ? "pill-ok" : c.status === "REVIEW" ? "pill-warn" : "pill-high";
            return (
              "<tr>" +
              '<td><span class="rule-id">' + escapeHtml(c.code) + "</span></td>" +
              "<td>" + escapeHtml(c.requirement) + "</td>" +
              '<td><span class="pill ' + pillCls + '">' + escapeHtml(c.status) + "</span></td>" +
              "<td>" + escapeHtml(c.detail) + "</td>" +
              "</tr>"
            );
          })
          .join("");
        checklistContainer.innerHTML =
          '<div class="checklist-card">' +
          '<h3 class="findings-group-title">' +
          escapeHtml(tr("scan.checklist.title", { name: payload.preset.name })) +
          "</h3>" +
          '<p class="muted-note">' + escapeHtml(payload.preset.checklist_note) + "</p>" +
          '<div class="table-wrap"><table class="data-table">' +
          "<thead><tr><th>" + escapeHtml(tr("scan.checklist.item")) +
          "</th><th>" + escapeHtml(tr("scan.checklist.req")) +
          "</th><th>" + escapeHtml(tr("scan.checklist.status")) +
          "</th><th>" + escapeHtml(tr("tbl.summary")) + "</th></tr></thead>" +
          "<tbody>" + chkRows + "</tbody></table></div></div>";
      } else {
        checklistContainer.innerHTML = "";
      }
    }

    if (!payload.findings || payload.findings.length === 0) {
      findingsContainer.innerHTML =
        '<div class="clean-file-banner">' +
        '<span class="pill pill-ok">CLEAN</span>' +
        "<span>" + escapeHtml(tr("scan.clean.all")) + "</span>" +
        "</div>";
    } else {
      var HIGH_LIMIT = 50;
      var collapseAttr = payload.findings.length > 30 ? "" : " open";
      var highItems = payload.findings.filter(function (f) {
        return (f.severity || "").toLowerCase() === "high";
      });
      var warnItems = payload.findings.filter(function (f) {
        return (f.severity || "").toLowerCase() === "warn";
      });
      var infoItems = payload.findings.filter(function (f) {
        return (f.severity || "").toLowerCase() === "info";
      });

      var htmlParts = [];
      htmlParts.push(
        '<h3 class="findings-group-title">' +
          escapeHtml(tr("scan.sec.high", { n: highItems.length })) +
          "</h3>"
      );
      if (highItems.length === 0) {
        htmlParts.push('<p class="muted-note">' + escapeHtml(tr("scan.sec.high_none")) + "</p>");
      } else if (highItems.length <= HIGH_LIMIT) {
        htmlParts.push(buildFindingsTableHtml(highItems, payload.redact));
      } else {
        htmlParts.push(buildFindingsTableHtml(highItems.slice(0, HIGH_LIMIT), payload.redact));
        htmlParts.push(
          '<details class="more-findings"><summary>' +
            escapeHtml(
              tr("scan.sec.show_all", {
                total: highItems.length,
                more: highItems.length - HIGH_LIMIT,
              })
            ) +
            "</summary>" +
            buildFindingsTableHtml(highItems.slice(HIGH_LIMIT), payload.redact) +
            "</details>"
        );
      }

      if (warnItems.length > 0) {
        htmlParts.push(
          '<details class="sev-group"' +
            collapseAttr +
            "><summary>" +
            escapeHtml(tr("scan.sec.warn", { n: warnItems.length })) +
            "</summary>" +
            buildFindingsTableHtml(warnItems, payload.redact) +
            "</details>"
        );
      }

      if (infoItems.length > 0) {
        htmlParts.push(
          '<details class="sev-group"' +
            collapseAttr +
            "><summary>" +
            escapeHtml(tr("scan.sec.info", { n: infoItems.length })) +
            "</summary>" +
            buildFindingsTableHtml(infoItems, payload.redact) +
            "</details>"
        );
      }

      findingsContainer.innerHTML = htmlParts.join("\n");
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
    if (selectedFiles.size === 0 || isScanning) return;
    showError("");

    var sMinStr = scaleMinInput ? scaleMinInput.value.trim() : "";
    var sMaxStr = scaleMaxInput ? scaleMaxInput.value.trim() : "";
    var scaleMin = sMinStr !== "" ? parseInt(sMinStr, 10) : null;
    var scaleMax = sMaxStr !== "" ? parseInt(sMaxStr, 10) : null;
    if ((scaleMin === null) !== (scaleMax === null) || (scaleMin !== null && (isNaN(scaleMin) || isNaN(scaleMax) || scaleMin >= scaleMax))) {
      showError(tr("scan.err.scale"));
      return;
    }
    var dateSeeds = dateSeedsInput ? dateSeedsInput.value.trim() : "";

    isScanning = true;
    runScanBtn.disabled = true;
    runScanBtn.classList.add("is-busy");
    runScanBtn.textContent = tr("scan.running");
    startProgress();
    var scanOk = false;

    try {
      await ensureEngine();

      setProgress("read", 0, null, true);
      var entries = Array.from(selectedFiles.entries());
      var filePayloads = [];
      var transferables = [];
      for (var i = 0; i < entries.length; i++) {
        var name = entries[i][0];
        var file = entries[i][1];
        var buf = await file.arrayBuffer();
        filePayloads.push({ name: name, buffer: buf });
        transferables.push(buf);
      }

      var resp = await postWorker(
        {
          type: "scan",
          files: filePayloads,
          redact: redactToggle.checked,
          preset: presetSelect ? presetSelect.value : "",
          scaleMin: scaleMin,
          scaleMax: scaleMax,
          dateSeeds: dateSeeds,
        },
        transferables
      );
      if (resp && resp.payload) {
        renderResults(resp.payload);
        scanOk = true;
      }
    } catch (err) {
      showError(tr("scan.err.failed", { msg: err && err.message ? err.message : String(err) }));
    } finally {
      isScanning = false;
      stopProgress(scanOk);
      runScanBtn.classList.remove("is-busy");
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
    if (checklistContainer) checklistContainer.innerHTML = "";
    findingsContainer.innerHTML = "";
    cleanFilesContainer.innerHTML = "";
    warningsContainer.innerHTML = "";
    showError("");
    renderFileList();
    if (worker && engineReady && !isScanning) {
      postWorker({ type: "clear" }).catch(function () {});
    }
  }

  // Re-translate dynamic text when language toggles
  if (window.SourceLintI18n) {
    window.SourceLintI18n.onChange(function () {
      engineStatus.textContent = tr(engineStatusKey, engineStatusVars);
      loadEngineBtn.textContent = tr(engineBtnKey);
      runScanBtn.textContent = tr(isScanning ? "scan.running" : "scan.run");
      if (progressBox && !progressBox.hidden) renderProgress();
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
    if (worker && engineReady && hasCachedResult && !isScanning) {
      postWorker({ type: "rerender", redact: redactToggle.checked })
        .then(function (resp) {
          if (resp && resp.payload) {
            renderResults(resp.payload);
          }
        })
        .catch(function () {});
    }
  });

  function exportPdfViaPrint(htmlDoc) {
    var iframe = document.createElement("iframe");
    iframe.style.position = "fixed";
    iframe.style.right = "0";
    iframe.style.bottom = "0";
    iframe.style.width = "0";
    iframe.style.height = "0";
    iframe.style.border = "0";
    iframe.setAttribute("aria-hidden", "true");
    document.body.appendChild(iframe);

    var cleanup = function () {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
    };

    iframe.onload = function () {
      try {
        var win = iframe.contentWindow;
        if (win) {
          win.focus();
          win.onafterprint = cleanup;
          win.print();
          window.setTimeout(cleanup, 60000);
          return;
        }
      } catch (_err) {
        // Fall back below
      }
      cleanup();
    };
    iframe.srcdoc = htmlDoc;
  }

  dlPdfBtn.addEventListener("click", function () {
    if (lastReports && lastReports.html) {
      exportPdfViaPrint(lastReports.html);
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
