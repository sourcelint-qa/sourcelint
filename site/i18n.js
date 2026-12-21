/* SourceLint client-side EN / 中文 i18n helper (zero dependencies, localStorage persistence). */
(function () {
  "use strict";

  var STORAGE_KEY = "sourcelint_lang";
  var listeners = [];

  var DICT = {
    en: {
      // Meta & Nav
      "title.index": "SourceLint — Pre-submission QA for Academic Source Data",
      "title.scan": "SourceLint Browser Scanner — 100% Local WebAssembly QA",
      "nav.home": "Home",
      "nav.quickstart": "Quickstart",
      "nav.scanner": "Browser Scanner",
      "nav.rules": "Rulebook",
      "nav.sample": "Sample Report",
      "nav.faq": "FAQ",
      "nav.review": "Expert Review",
      "lang.btn": "中文",
      "lang.aria": "Switch language to Chinese",

      // Hero (index)
      "hero.eyebrow": "Pre-submission Source Data Linter",
      "hero.title": "SourceLint — Pre-submission QA for Academic Source Data",
      "hero.sub": "100% offline, zero-LLM, open-source checks for placeholders, PRNG sequences, copy-shifted duplicates, and Excel anomalies. Your data never leaves your machine.",
      "hero.cta.scanner": "Try In-Browser Scanner (Local)",
      "hero.cta.github": "View on GitHub",
      "hero.cta.review": "Request Expert Review",
      "badge.license": "AGPL-3.0 Open Source",
      "badge.offline": "100% Local / Offline",
      "badge.noupload": "Zero Data Uploads",
      "badge.engine": "Deterministic Python Engine",

      // Quickstart (index)
      "qs.title": "Quickstart",
      "qs.sub": "Run air-gapped sanity checks on a single workbook or an entire manuscript Source Data directory (<code>.xlsx</code>, <code>.xlsm</code>, <code>.xls</code>, <code>.csv</code>, <code>.tsv</code>) in under a second.",
      "qs.terminal": "Terminal (Python 3.9+)",
      "qs.copy": "Copy",
      "qs.copied": "Copied",
      "qs.wasm_note": "<strong>No Python installed?</strong> <a href=\"./scan.html\"><strong>Try In-Browser Scanner (Local) &rarr;</strong></a> Runs locally via WebAssembly (Pyodide) — zero data leaves your browser.",

      // Rulebook (index)
      "rules.title": "What It Checks (<code>SL-*</code> Rulebook)",
      "rules.sub": "Every check emits a standardized rule ID, severity, exact cell coordinates, and a practical next step for human review. Raw values stay redacted by default.",
      "rules.col.id": "Rule ID",
      "rules.col.sev": "Default Severity",
      "rules.col.cat": "Category",
      "rules.col.desc": "What it checks",
      "rule.prng001.cat": "Seeded PRNG",
      "rule.prng001.desc": "Detects numeric runs reproducing common seeded NumPy or Python <code>random</code> streams (exact or linear <code>a*x + b</code>).",
      "rule.prng002.cat": "Placeholders &amp; Patterns",
      "rule.prng002.desc": "Flags <code>TODO</code>/<code>TBD</code>/<code>dummy</code> text, Excel error codes (<code>#DIV/0!</code>), constant columns, arithmetic series, repeated blocks, and <code>-999</code> sentinels.",
      "rule.dup001.cat": "Exact / Near Duplication",
      "rule.dup001.desc": "Finds identical or re-rounded numeric columns, subsequences, and whole sheets within a workbook or across files via rolling hashes.",
      "rule.dup002.cat": "Copy-Shift Duplication",
      "rule.dup002.desc": "Detects columns or subsequences (length &ge; 6) related by a constant offset (<code>y = x + b</code>) or linear transform (<code>|r| &ge; 0.9999</code>).",
      "rule.stat001.cat": "GRIM Consistency",
      "rule.stat001.desc": "Checks whether reported means in <code>Mean</code>/<code>N</code> tables are mathematically possible for integer-scale measurements.",
      "rule.stat002.cat": "Summary Row Verification",
      "rule.stat002.desc": "Recomputes <code>Mean</code>, <code>SD</code>, <code>SEM</code>, <code>Median</code>, <code>N</code>, <code>Sum</code>, <code>Min</code>, and <code>Max</code> rows against the raw values above them.",
      "rule.stat003.cat": "Repeated Error Values",
      "rule.stat003.desc": "Flags identical multi-decimal SD/SEM values or repeated <code>(Mean, SD/SEM)</code> tuples across independent groups.",
      "rule.stat004.cat": "Terminal Digits",
      "rule.stat004.desc": "Low-severity informational chi-square note when terminal digits are unusually uniform or skewed (<code>N &ge; 50</code>).",
      "rule.excel001.cat": "Mixed Formula / Hardcoded",
      "rule.excel001.desc": "Inspects <code>.xlsx</code>/<code>.xlsm</code> formulas to catch columns or rows where most cells use formulas but one or more are hardcoded numbers.",
      "rule.excel002.cat": "Hidden Numeric Data",
      "rule.excel002.desc": "Flags hidden worksheets, rows, or columns containing numeric data so leftover drafts are not submitted accidentally.",

      // Sample Report (index)
      "sample.title": "Sample Redacted Report Preview",
      "sample.sub": "Reports are generated locally as standalone Markdown, static HTML, or JSON. Raw unpublished cell values are redacted by default (opt in with <code>--show-values</code>).",
      "sample.chrome.left": "sourcelint_report.html — local static file",
      "sample.chrome.right": "SourceLint v0.6.0 · 0.29 s · 100% offline",
      "disclaimer.html": "<strong>Disclaimer:</strong> Pre-submission QA tool only. Flags indicate statistical or structural anomalies requiring human review, <strong>NOT</strong> proof of misconduct or fabrication.",
      "sample.meta.target": "<strong>Target:</strong> <code>./manuscript_source_data</code>",
      "sample.meta.scanned": "<strong>Scanned:</strong> 3 files, 6 sheets, 18 numeric columns",
      "sample.meta.raw": "<strong>Raw values:</strong> <span class=\"redacted-tag\">[redacted]</span>",
      "kpi.clean": "Clean Files",
      "tbl.rule": "Rule ID",
      "tbl.sev": "Severity",
      "tbl.loc": "File &rarr; Sheet &rarr; Column/Range",
      "tbl.summary": "Summary",
      "tbl.action": "Recommended Action",
      "sample.row1.sum": "30 consecutive values reproduce <code>numpy.random.default_rng(42).standard_normal()</code> within rounding to 6 decimals.",
      "sample.row1.act": "Verify against raw instrument exports; replace any leftover plotting-template values with final experimental data.",
      "sample.row2.sum": "12 consecutive values differ from <code>Panel_a &rarr; B (Control) &rarr; rows 2-13</code> by a constant offset <span class=\"redacted-tag\">[redacted]</span>.",
      "sample.row2.act": "Confirm whether this is an intentional baseline-adjusted column or an accidental copy-shift between groups.",
      "sample.row3.sum": "Column has 11 formula cells but 1 hardcoded numeric value at row 7 (<span class=\"redacted-tag\">[redacted]</span>).",
      "sample.row3.act": "Inspect cell <code>E7</code> in Excel to confirm whether the formula was unintentionally overwritten.",
      "sample.clean": "<code>Fig3_Control_SourceData.csv</code> — 6 numeric columns, 60 rows, summary rows verified: <strong>0 HIGH, 0 WARN, 0 INFO</strong>.",

      // Expert Review (index)
      "faq.title": "Frequently Asked Questions",
      "faq.sub": "Common questions from PIs, authors, and data managers about privacy, supported formats, and interpreting flags.",
      "faq.q1": "Do my unpublished files ever leave my computer or get sent to an AI?",
      "faq.a1": "No. SourceLint has no backend server, no cloud APIs, no LLMs, and no telemetry. The browser scanner runs 100% locally inside your browser via Pyodide WebAssembly (you can even disconnect from Wi-Fi after the engine loads), and the CLI and MCP server run completely offline on your machine.",
      "faq.q2": "Which file formats and journals are supported?",
      "faq.a2": "Supports <code>.xlsx</code>, <code>.xlsm</code>, <code>.xls</code>, <code>.csv</code>, <code>.tsv</code>, GraphPad Prism (<code>.pzfx</code>), LibreOffice Calc (<code>.ods</code>), and <code>.zip</code> archives. SourceLint works for <strong>any peer-reviewed journal</strong>, preprint, or data repository, with optional built-in checklist presets for <em>Nature</em> Portfolio, <em>Science</em> Family, <em>Cell Press</em>, and <em>eLife</em>.",
      "faq.q3": "Does a HIGH flag mean data fabrication or misconduct?",
      "faq.a3": "No. SourceLint is a pre-submission QA linter, not an automated misconduct detector. Shared control groups, re-plotted reference curves, unit conversions, or intentional simulations are common benign causes. Every flag provides exact file, sheet, column, and row coordinates so you can verify against raw lab records.",
      "faq.q4": "Will my unpublished numbers appear in the exported report?",
      "faq.a4": "Not by default. All Markdown, HTML, JSON, and PDF reports redact raw cell values unless you explicitly opt in (<code>--show-values</code> in CLI or unchecking \"Redact raw values\" in the browser scanner), making reports safe to share with co-authors or external reviewers.",
      "faq.q5": "Why does the first browser scan take longer than subsequent scans?",
      "faq.a5": "On the first visit, your browser downloads the local Python WebAssembly engine and builds the cached PRNG reference index in local memory. Subsequent scans in the same session skip this step and usually finish in a few seconds.",
      "faq.q6": "Can I use SourceLint inside Claude, Cursor, or VS Code?",
      "faq.a6": "Yes. Install <code>pip install \"sourcelint[mcp]\"</code> and register <code>sourcelint-mcp</code> (also listed in the official MCP Registry as <code>io.github.sourcelint-qa/sourcelint</code>). Your AI assistant can then run local scans and summarize findings without uploading raw spreadsheets.",
      "faq.q7": "Is SourceLint free, and when should I request Expert Review?",
      "faq.a7": "SourceLint is completely free and open-source under <strong>AGPL-3.0</strong>. Most labs run it independently at zero cost. If you want an independent human second opinion on flagged items before submission—using only your redacted report or a read-only VDI—email <code>review@sourcelint.com</code> (optional mutual NDA available).",
      "review.title": "Confidential Pre-Submission Expert Review",
      "review.sub": "For PIs, senior authors, and R&amp;D teams who do not have time to run CLI checks—or want an independent second pair of eyes on flagged items before submitting to any peer-reviewed journal.",
      "review.card.title": "Independent QA Without Exposing Sensitive Data",
      "review.card.p": "Reviews can be conducted strictly from your locally generated redacted report or via your institution's read-only VDI environment. Every review produces a structured <strong>Pre-submission QA Audit Log</strong> suitable for internal lab records:",
      "review.li1": "Exact SourceLint rule version, scan parameters, and timestamps.",
      "review.li2": "Triage of every flagged anomaly separating benign artifacts from items to fix.",
      "review.li3": "Actionable human review notes referencing sheet, column, and row ranges.",
      "review.li4": "Confidential handling with zero third-party cloud or LLM processing.",
      "review.panel.title": "Request a Pre-Submission Review",
      "review.panel.p": "Send a brief note with your target submission timeline and approximate number of Source Data workbooks. No data attachments needed in the initial email.",
      "review.copy_email": "Copy Email",
      "review.form.journal": "Target journal",
      "review.form.timeline": "Submission timeline",
      "review.form.workbooks": "Source Data workbooks",
      "review.form.email": "Your email (optional)",
      "review.form.notes": "Brief note (no raw data)",
      "review.panel.btn": "Compose Email to Expert",
      "review.copy_inquiry": "Copy Inquiry Text",
      "review.status.copied": "Inquiry text copied — paste into any email client and send to review@sourcelint.com.",
      "review.status.mailto": "Opening your local mail client for review@sourcelint.com. No mail app? Click \"Copy Inquiry Text\".",
      "review.status.sending": "Sending inquiry...",
      "review.status.sent": "Inquiry sent! We typically reply within 24–48 hours.",
      "review.status.err": "Automatic submission failed — please click \"Copy Inquiry Text\" or email review@sourcelint.com directly.",
      "review.panel.resp": "Typical response within 24–48 hours · Optional mutual NDA available before reviewing flagged summaries.",
      "review.panel.scope": "<strong>Scope note:</strong> Deliverable is an internal Pre-submission QA Audit Log (rule version, timestamps, and human review notes). It is an independent quality check for authors—<strong>not</strong> an official journal endorsement, certification, or compliance guarantee.",

      // Footer
      "footer.index": "<strong>SourceLint</strong> · Licensed under <strong>AGPL-3.0</strong> · Zero analytics tracking on uploaded files (no uploads exist).",
      "footer.scan": "<strong>SourceLint</strong> · Licensed under <strong>AGPL-3.0</strong> · 100% client-side execution via Pyodide WebAssembly — zero file uploads, zero tracking.",
      "footer.cli": "CLI Quickstart",

      // Scanner page (scan.html & scan.js)
      "scan.eyebrow": "In-Browser WebAssembly Scanner (Local)",
      "scan.title": "Local Source Data Scanner",
      "scan.sub": "Drag and drop Excel or CSV Source Data files below. All parsing and <code>SL-*</code> rule checks run inside your browser via Pyodide WebAssembly—<strong>zero file bytes ever leave your device</strong>.",
      "scan.engine.idle": "Engine not loaded yet — click \"Load Scanner Engine\" or drop files to initialize locally.",
      "scan.engine.btn": "Load Scanner Engine",
      "scan.engine.loading_btn": "Loading...",
      "scan.engine.ready_btn": "Engine Ready",
      "scan.engine.retry_btn": "Retry Load Engine",
      "scan.engine.loading_wasm": "Loading Python engine locally (Pyodide WebAssembly)...",
      "scan.engine.loading_pkgs": "Loading NumPy, SciPy & micropip locally...",
      "scan.engine.loading_sl": "Installing SourceLint & Excel parsers locally...",
      "scan.engine.ready": "Ready (SourceLint v{version}) — all files stay on your device.",
      "scan.engine.error": "Could not initialize local Python engine.",
      "scan.engine.err_detail": "Engine initialization failed: {msg}",
      "scan.drop.title": "Drop Source Data files here",
      "scan.drop.sub": "Supports <code>.xlsx</code>, <code>.xlsm</code>, <code>.xls</code>, <code>.csv</code>, <code>.tsv</code>, <code>.pzfx</code> (GraphPad Prism), <code>.ods</code>, and <code>.zip</code>",
      "scan.drop.btn": "Choose Files",
      "scan.selected": "Selected Files",
      "scan.clear": "Clear All Data",
      "scan.adv.title": "Advanced Options (SPRITE integer scale & date seeds)",
      "scan.adv.sprite": "Integer scale bounds for SPRITE (e.g. Likert 1–5)",
      "scan.adv.dates": "Calendar date PRNG seeds (YYYY or YYYY-YYYY)",
      "scan.err.scale": "Please provide both Min and Max integers with Min < Max for SPRITE scale bounds.",
      "scan.preset.label": "Journal preset:",
      "scan.preset.none": "Standard QA (None)",
      "scan.checklist.title": "Journal Submission Checklist ({name})",
      "scan.checklist.item": "Item",
      "scan.checklist.req": "Requirement",
      "scan.checklist.status": "Status",
      "scan.redact": "Redact raw values in report <em>(recommended)</em>",
      "scan.run": "Run Local Scan",
      "scan.running": "Scanning locally...",
      "scan.progress.engine": "Loading local Python engine (first run downloads the engine, then it is cached)...",
      "scan.progress.read": "Reading files into browser memory...",
      "scan.progress.load": "Parsing workbooks...",
      "scan.progress.index": "Building PRNG reference index (first scan only)...",
      "scan.progress.sheet": "Checking sheet {current}/{total}: {name}",
      "scan.progress.dup": "Cross-sheet duplication check...",
      "scan.progress.summary": "Checking repeated summary values...",
      "scan.progress.excel": "Auditing Excel formulas & hidden data...",
      "scan.progress.preset": "Building journal checklist...",
      "scan.progress.report": "Generating reports...",
      "scan.progress.done": "Scan complete",
      "scan.progress.elapsed": "Elapsed: {s} s · all processing stays on this device",
      "scan.report.title": "SourceLint Local Scan Report",
      "scan.report.timing_idle": "100% in-browser · zero upload",
      "scan.report.timing": "SourceLint v{version} · {duration} s · 100% local",
      "scan.dl.pdf": "Download PDF (.pdf)",
      "scan.dl.md": "Download Markdown (.md)",
      "scan.dl.html": "Download HTML (.html)",
      "scan.dl.json": "Download JSON (.json)",
      "scan.meta.scanned": "<strong>Scanned:</strong> {files} file(s), {sheets} sheet(s), {cols} numeric column(s)",
      "scan.meta.raw": "<strong>Raw values:</strong> ",
      "scan.meta.redacted": "[redacted]",
      "scan.meta.shown": "shown",
      "scan.clean.all": "No anomalies were flagged across the scanned files.",
      "scan.clean.some": "No HIGH or WARN flags in: ",
      "scan.sec.high": "Top Priority Review (HIGH — {n})",
      "scan.sec.high_none": "No HIGH-priority anomalies were flagged.",
      "scan.sec.show_all": "Show all {total} HIGH findings (+{more} more)",
      "scan.sec.warn": "Warnings (WARN — {n})",
      "scan.sec.info": "Informational Notes (INFO — {n})",
      "scan.related": "Related:",
      "scan.values": "Values:",
      "scan.warnings": "Warnings:",
      "scan.err.skipped": "Skipped unsupported file(s): {files}. Supported formats: .xlsx, .xlsm, .xls, .csv, .tsv, .pzfx, .ods, .zip.",
      "scan.err.failed": "Scan failed: {msg}",
    },

    zh: {
      // Meta & Nav
      "title.index": "SourceLint — 学术论文 Source Data 投稿前离线质检工具",
      "title.scan": "SourceLint 浏览器本地扫描器 — 100% 离线 WebAssembly 质检",
      "nav.home": "首页",
      "nav.quickstart": "快速开始",
      "nav.scanner": "浏览器扫描器",
      "nav.rules": "检测规则",
      "nav.sample": "报告示例",
      "nav.faq": "常见问题",
      "nav.review": "专家复核",
      "lang.btn": "EN",
      "lang.aria": "Switch language to English",

      // Hero (index)
      "hero.eyebrow": "投稿前 Source Data 质量检查工具",
      "hero.title": "SourceLint — 学术论文 Source Data 投稿前质检",
      "hero.sub": "100% 本地离线、零大模型依赖、开源免费。自动筛查占位符、伪随机数序列、平移复制数据与 Excel 公式/隐藏项异常——您的数据绝不离开本机。",
      "hero.cta.scanner": "在线体验浏览器扫描器（本地运行）",
      "hero.cta.github": "访问 GitHub",
      "hero.cta.review": "预约专家复核",
      "badge.license": "AGPL-3.0 开源协议",
      "badge.offline": "100% 本地 / 离线运行",
      "badge.noupload": "零数据上传",
      "badge.engine": "确定性 Python 引擎",

      // Quickstart (index)
      "qs.title": "快速开始（命令行）",
      "qs.sub": "在断网或本地环境下，1 秒内完成单个工作簿或整套投稿 Source Data 文件夹（<code>.xlsx</code>、<code>.xlsm</code>、<code>.xls</code>、<code>.csv</code>、<code>.tsv</code>）的完整性检查。",
      "qs.terminal": "终端（Python 3.9+）",
      "qs.copy": "复制",
      "qs.copied": "已复制",
      "qs.wasm_note": "<strong>本地没有安装 Python？</strong> <a href=\"./scan.html\"><strong>直接使用浏览器扫描器（本地运行）&rarr;</strong></a> 基于 Pyodide WebAssembly 在浏览器本地运行，文件绝不上传至任何服务器。",

      // Rulebook (index)
      "rules.title": "检测规则一览（<code>SL-*</code> 规则库）",
      "rules.sub": "每条规则均输出标准化编号、严重级别、精确的单元格定位与人工核查建议；原始未发表数值默认脱敏隐藏。",
      "rules.col.id": "规则编号",
      "rules.col.sev": "默认级别",
      "rules.col.cat": "检测类别",
      "rules.col.desc": "检测内容说明",
      "rule.prng001.cat": "常见种子伪随机数",
      "rule.prng001.desc": "检测与常见固定种子（NumPy / Python <code>random</code>）输出完全一致或呈线性变换（<code>a*x + b</code>）的连续数值序列。",
      "rule.prng002.cat": "占位符与合成模式",
      "rule.prng002.desc": "标记 <code>TODO</code>/<code>TBD</code>/<code>dummy</code> 占位文本、Excel 错误值（<code>#DIV/0!</code>）、全常数列、严格等差数列、循环重复块及 <code>-999</code> 缺失哨兵值。",
      "rule.dup001.cat": "精确 / 近似重复",
      "rule.dup001.desc": "通过滚动哈希快速定位跨工作表或跨文件的完全相同列、重复片段、四舍五入后的近似重复以及整表重复。",
      "rule.dup002.cat": "平移 / 缩放复制",
      "rule.dup002.desc": "识别不同列或子序列（长度 &ge; 6）之间存在固定平移（<code>y = x + b</code>）或线性缩放关系（<code>|r| &ge; 0.9999</code>）的疑似复制数据。",
      "rule.stat001.cat": "GRIM 均值一致性",
      "rule.stat001.desc": "针对整数型量表/计数数据，检验 <code>Mean</code> 与 <code>N</code> 列中的报告均值在数学上是否可能由整数之和得到。",
      "rule.stat002.cat": "汇总行核验",
      "rule.stat002.desc": "根据上方原始数据重新计算 <code>Mean</code>、<code>SD</code>、<code>SEM</code>、<code>Median</code>、<code>N</code>、<code>Sum</code>、<code>Min</code>、<code>Max</code> 汇总行，标记不一致项。",
      "rule.stat003.cat": "重复汇总 / 误差值",
      "rule.stat003.desc": "标记不同独立分组之间出现完全相同的多位小数 SD/SEM 误差值，或重复出现的 <code>(Mean, SD/SEM)</code> 数值对。",
      "rule.stat004.cat": "末位数字分布提示",
      "rule.stat004.desc": "仅在大样本（<code>N &ge; 50</code>）下对末位数字卡方分布异常给出低优先级 <code>INFO</code> 提示。",
      "rule.excel001.cat": "公式与硬编码混用",
      "rule.excel001.desc": "检查 <code>.xlsx</code>/<code>.xlsm</code> 底层公式，标记整列或整行大部分使用公式、但个别单元格被手动覆写为硬编码数值的情况。",
      "rule.excel002.cat": "隐藏数值数据",
      "rule.excel002.desc": "检测工作簿中包含数值数据的隐藏工作表、隐藏行或隐藏列，避免误将草稿或未清理数据随稿提交。",

      // Sample Report (index)
      "sample.title": "脱敏报告示例预览",
      "sample.sub": "报告完全在本地生成，支持独立 Markdown、静态 HTML 和 JSON 格式。默认隐藏未发表的原始数据值（如需显示可加 <code>--show-values</code> 参数）。",
      "sample.chrome.left": "sourcelint_report.html — 本地静态报告文件",
      "sample.chrome.right": "SourceLint v0.6.0 · 0.29 秒 · 100% 离线",
      "disclaimer.html": "<strong>免责声明：</strong>本工具仅用于投稿前数据质量自查。标记项仅表示存在需人工复核的统计或结构异常，<strong>绝不构成</strong>学术不端或数据造假的证明。",
      "sample.meta.target": "<strong>扫描目录：</strong><code>./manuscript_source_data</code>",
      "sample.meta.scanned": "<strong>扫描范围：</strong>3 个文件，6 个工作表，18 个数值列",
      "sample.meta.raw": "<strong>原始数值：</strong><span class=\"redacted-tag\">[已脱敏]</span>",
      "kpi.clean": "无异常文件",
      "tbl.rule": "规则编号",
      "tbl.sev": "级别",
      "tbl.loc": "文件 &rarr; 工作表 &rarr; 列/行范围",
      "tbl.summary": "异常摘要",
      "tbl.action": "建议核查操作",
      "sample.row1.sum": "连续 30 个数值在 6 位小数精度内与 <code>numpy.random.default_rng(42).standard_normal()</code> 完全一致。",
      "sample.row1.act": "请对照原始仪器导出数据核实，替换可能残留的绘图脚本模拟值。",
      "sample.row2.sum": "连续 12 个数值与 <code>Panel_a &rarr; B (Control) &rarr; rows 2-13</code> 仅相差一个固定平移量 <span class=\"redacted-tag\">[已脱敏]</span>。",
      "sample.row2.act": "请确认该列是否为有意的基线校正结果，或不同分组间的误复制平移。",
      "sample.row3.sum": "该列包含 11 个公式单元格，但第 7 行为硬编码数值（<span class=\"redacted-tag\">[已脱敏]</span>）。",
      "sample.row3.act": "请在 Excel 中检查单元格 <code>E7</code>，确认公式是否被意外覆写。",
      "sample.clean": "<code>Fig3_Control_SourceData.csv</code> — 6 个数值列、60 行数据，汇总行全部通过核验：<strong>0 HIGH，0 WARN，0 INFO</strong>。",

      // Expert Review (index)
      "faq.title": "常见问题（FAQ）",
      "faq.sub": "课题组 PI、通讯作者与数据管理员最常关心的数据隐私、支持格式与结果解读问题。",
      "faq.q1": "未发表的数据会离开本机，或被上传给大模型吗？",
      "faq.a1": "绝对不会。SourceLint 没有任何后端服务器、云端 API、大模型调用或统计埋点。浏览器扫描器通过 Pyodide WebAssembly 100% 在您本机内存中运算（引擎加载后甚至可以断开 Wi-Fi 使用），命令行与 MCP 服务也全程本地离线运行。",
      "faq.q2": "支持哪些文件格式和期刊？",
      "faq.a2": "支持 <code>.xlsx</code>、<code>.xlsm</code>、<code>.xls</code>、<code>.csv</code>、<code>.tsv</code>、GraphPad Prism（<code>.pzfx</code>）、LibreOffice Calc（<code>.ods</code>）及 <code>.zip</code> 压缩包。适用于<strong>任意同行评审学术期刊</strong>、预印本或数据仓储投稿，并内置了 <em>Nature</em>、<em>Science</em>、<em>Cell Press</em>、<em>eLife</em> 的可选核对清单预设。",
      "faq.q3": "扫出 HIGH 级标记就代表数据造假或学术不端吗？",
      "faq.a3": "不是。SourceLint 是投稿前质量自查工具，绝非学术不端判定工具。跨图复用同一对照组、重绘参考曲线、单位换算或有意的模拟数据都是常见的正常原因。每条标记都会给出精确的“文件 → 工作表 → 列 → 行号”定位，方便对照原始实验记录核实。",
      "faq.q4": "导出的报告里会泄露未发表的原始数值吗？",
      "faq.a4": "默认不会。所有 Markdown、HTML、JSON 和 PDF 报告默认对原始单元格数值进行脱敏隐藏，只有在您主动开启（命令行加 <code>--show-values</code> 或浏览器取消勾选“隐藏原始数值”）时才会显示，便于安全分享给合作者或审阅人。",
      "faq.q5": "为什么浏览器第一次扫描比后面慢一些？",
      "faq.a5": "首次打开时，浏览器需要先下载本地 Python WebAssembly 引擎并在内存中构建伪随机数参考索引。同一会话内后续扫描会直接复用缓存，通常几秒即可完成。",
      "faq.q6": "可以在 Claude、Cursor 或 VS Code 里直接让 AI 调用 SourceLint 吗？",
      "faq.a6": "可以。执行 <code>pip install \"sourcelint[mcp]\"</code> 并注册 <code>sourcelint-mcp</code>（已收录至官方 MCP Registry：<code>io.github.sourcelint-qa/sourcelint</code>），AI 助手即可在本机直接调用扫描并汇总核查建议，全程无需上传原始表格。",
      "faq.q7": "SourceLint 收费吗？什么时候需要专家人工复核？",
      "faq.a7": "SourceLint 基于 <strong>AGPL-3.0</strong> 完全免费开源，绝大多数课题组可零成本独立使用。如果您在投稿前希望对标记项做一次独立的第三方人工分诊（仅需脱敏报告或通过贵单位只读 VDI），可发邮件至 <code>review@sourcelint.com</code>（支持先签双向 NDA）。",
      "review.title": "保密的投稿前专家人工复核",
      "review.sub": "面向无暇操作命令行、或希望在向任意学术期刊投稿前对标记项进行独立二次核查的课题组 PI、通讯作者与研发团队。",
      "review.card.title": "无需外泄敏感数据的独立质量核查",
      "review.card.p": "复核可完全基于您本地生成的脱敏报告进行，或通过贵单位的只读 VDI 虚拟桌面环境完成。每次复核均交付结构化的<strong>投稿前 QA 核查日志（Pre-submission QA Audit Log）</strong>，便于课题组内部留档：",
      "review.li1": "记录准确的 SourceLint 规则版本、扫描参数与核查时间戳。",
      "review.li2": "逐项分诊标记结果，区分正常实验现象与需要修正的疏漏。",
      "review.li3": "提供精确到工作表、列与行号的可执行人工复核意见。",
      "review.li4": "全程严格保密，零第三方云端或大模型处理。",
      "review.panel.title": "预约投稿前人工复核",
      "review.panel.p": "请简述您的计划投稿时间与大概的 Source Data 工作簿数量，初次联系无需附带任何原始数据文件。",
      "review.copy_email": "复制邮箱",
      "review.form.journal": "目标期刊",
      "review.form.timeline": "计划投稿时间",
      "review.form.workbooks": "Source Data 文件数",
      "review.form.email": "您的回复邮箱（选填）",
      "review.form.notes": "简要说明（请勿附带原始数据）",
      "review.panel.btn": "生成邮件联系专家",
      "review.copy_inquiry": "一键复制咨询内容",
      "review.status.copied": "咨询内容已复制，可直接粘贴到任意邮箱发送至 review@sourcelint.com。",
      "review.status.mailto": "正在唤起本地邮件客户端（收件人 review@sourcelint.com）。若未安装邮件客户端，请点击上方“一键复制咨询内容”。",
      "review.status.sending": "正在发送咨询...",
      "review.status.sent": "咨询已发送！我们通常在 24–48 小时内回复。",
      "review.status.err": "自动发送失败，请点击“一键复制咨询内容”或直接发邮件至 review@sourcelint.com。",
      "review.panel.resp": "通常在 24–48 小时内回复 · 复核脱敏摘要前可按需签署双向保密协议（NDA）。",
      "review.panel.scope": "<strong>范围说明：</strong>交付物为课题组内部使用的《投稿前 QA 核查日志》（含规则版本、时间戳与人工核查记录），属于面向作者的独立质量检查，<strong>不代表</strong>任何期刊的官方背书、认证或合规担保。",

      // Footer
      "footer.index": "<strong>SourceLint</strong> · 采用 <strong>AGPL-3.0</strong> 开源协议 · 对上传文件零统计追踪（根本不存在任何文件上传）。",
      "footer.scan": "<strong>SourceLint</strong> · 采用 <strong>AGPL-3.0</strong> 开源协议 · 基于 Pyodide WebAssembly 100% 浏览器本地运行——零上传、零追踪。",
      "footer.cli": "命令行快速开始",

      // Scanner page (scan.html & scan.js)
      "scan.eyebrow": "浏览器端 WebAssembly 扫描器（本地运行）",
      "scan.title": "本地 Source Data 扫描器",
      "scan.sub": "将 Excel 或 CSV 格式的 Source Data 文件拖放到下方即可检测。所有文件解析与 <code>SL-*</code> 规则运算均通过 Pyodide WebAssembly 在您的浏览器本地执行——<strong>零字节数据离开您的设备</strong>。",
      "scan.engine.idle": "本地引擎尚未加载 — 点击“加载扫描引擎”或直接拖入文件即可自动初始化。",
      "scan.engine.btn": "加载扫描引擎",
      "scan.engine.loading_btn": "加载中...",
      "scan.engine.ready_btn": "引擎已就绪",
      "scan.engine.retry_btn": "重试加载引擎",
      "scan.engine.loading_wasm": "正在本地加载 Python 引擎（Pyodide WebAssembly）...",
      "scan.engine.loading_pkgs": "正在本地加载 NumPy、SciPy 与 micropip...",
      "scan.engine.loading_sl": "正在本地安装 SourceLint 与 Excel 解析器...",
      "scan.engine.ready": "引擎就绪（SourceLint v{version}）— 所有文件仅保留在您的本机内存中。",
      "scan.engine.error": "本地 Python 引擎初始化失败。",
      "scan.engine.err_detail": "引擎初始化失败：{msg}",
      "scan.drop.title": "将 Source Data 文件拖放到此处",
      "scan.drop.sub": "支持 <code>.xlsx</code>、<code>.xlsm</code>、<code>.xls</code>、<code>.csv</code>、<code>.tsv</code>、<code>.pzfx</code>（GraphPad Prism）、<code>.ods</code> 与 <code>.zip</code> 压缩包",
      "scan.drop.btn": "选择文件",
      "scan.selected": "已选文件",
      "scan.clear": "清空全部数据",
      "scan.adv.title": "高级选项（SPRITE 整数范围与日期种子）",
      "scan.adv.sprite": "SPRITE 整数刻度范围（如 Likert 1–5）",
      "scan.adv.dates": "日历日期伪随机种子（如 2025 或 2024-2026）",
      "scan.err.scale": "使用 SPRITE 范围校验时，请同时填写最小值与最大值，且最小值必须小于最大值。",
      "scan.preset.label": "期刊清单预设：",
      "scan.preset.none": "标准质检（无预设）",
      "scan.checklist.title": "期刊投稿核对清单（{name}）",
      "scan.checklist.item": "编号",
      "scan.checklist.req": "核查要求",
      "scan.checklist.status": "状态",
      "scan.redact": "报告中隐藏原始数值<em>（推荐）</em>",
      "scan.run": "开始本地扫描",
      "scan.running": "正在本地扫描...",
      "scan.progress.engine": "正在加载本地 Python 引擎（首次需下载引擎，之后自动缓存）...",
      "scan.progress.read": "正在将文件读入浏览器内存...",
      "scan.progress.load": "正在解析工作簿...",
      "scan.progress.index": "正在构建伪随机数参考索引（仅首次扫描）...",
      "scan.progress.sheet": "正在检查工作表 {current}/{total}：{name}",
      "scan.progress.dup": "正在进行跨表重复数据检测...",
      "scan.progress.summary": "正在检查重复汇总值...",
      "scan.progress.excel": "正在审查 Excel 公式与隐藏数据...",
      "scan.progress.preset": "正在生成期刊核对清单...",
      "scan.progress.report": "正在生成报告...",
      "scan.progress.done": "扫描完成",
      "scan.progress.elapsed": "已用时 {s} 秒 · 全部处理均在本机完成",
      "scan.report.title": "SourceLint 本地扫描报告",
      "scan.report.timing_idle": "100% 浏览器本地运行 · 零上传",
      "scan.report.timing": "SourceLint v{version} · {duration} 秒 · 100% 本地运行",
      "scan.dl.pdf": "导出 PDF (.pdf)",
      "scan.dl.md": "下载 Markdown (.md)",
      "scan.dl.html": "下载 HTML (.html)",
      "scan.dl.json": "下载 JSON (.json)",
      "scan.meta.scanned": "<strong>已扫描：</strong>{files} 个文件，{sheets} 个工作表，{cols} 个数值列",
      "scan.meta.raw": "<strong>原始数值：</strong>",
      "scan.meta.redacted": "[已脱敏]",
      "scan.meta.shown": "已显示",
      "scan.clean.all": "所扫描的文件中未触发任何异常标记。",
      "scan.clean.some": "以下文件无 HIGH 或 WARN 标记：",
      "scan.sec.high": "优先复核项（HIGH — {n} 条）",
      "scan.sec.high_none": "未检测到 HIGH 级高优先级异常。",
      "scan.sec.show_all": "展开全部 {total} 条 HIGH 标记（还有 {more} 条）",
      "scan.sec.warn": "警告项（WARN — {n} 条）",
      "scan.sec.info": "参考提示（INFO — {n} 条）",
      "scan.related": "关联位置：",
      "scan.values": "数值证据：",
      "scan.warnings": "解析警告：",
      "scan.err.skipped": "已跳过不支持的文件：{files}。支持格式：.xlsx, .xlsm, .xls, .csv, .tsv, .pzfx, .ods, .zip。",
      "scan.err.failed": "扫描失败：{msg}",
    },
  };

  function detectInitialLang() {
    try {
      var params = new URLSearchParams(window.location.search);
      var q = params.get("lang");
      if (q === "zh" || q === "en") return q;
      var saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved === "zh" || saved === "en") return saved;
      var langs = Array.isArray(navigator.languages) && navigator.languages.length
        ? navigator.languages
        : [navigator.language || ""];
      for (var i = 0; i < langs.length; i++) {
        var code = String(langs[i] || "").toLowerCase();
        if (code.indexOf("zh") === 0) return "zh";
        if (code.indexOf("en") === 0) return "en";
      }
    } catch (_err) {
      // Ignore storage/URL errors
    }
    return "en";
  }

  var currentLang = detectInitialLang();

  function t(key, vars) {
    var table = DICT[currentLang] || DICT.en;
    var val = Object.prototype.hasOwnProperty.call(table, key)
      ? table[key]
      : DICT.en[key] || key;
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        val = val.replace(new RegExp("\\{" + k + "\\}", "g"), String(vars[k]));
      });
    }
    return val;
  }

  function applyDom() {
    document.documentElement.lang = currentLang === "zh" ? "zh-CN" : "en";

    var titleKey = document.body && document.body.getAttribute("data-page-title");
    if (titleKey) {
      document.title = t(titleKey);
    }

    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      var key = el.getAttribute("data-i18n");
      if (key && (Object.prototype.hasOwnProperty.call(DICT[currentLang] || {}, key) || Object.prototype.hasOwnProperty.call(DICT.en, key))) {
        el.textContent = t(key);
      }
    });

    document.querySelectorAll("[data-i18n-html]").forEach(function (el) {
      var key = el.getAttribute("data-i18n-html");
      if (key && (Object.prototype.hasOwnProperty.call(DICT[currentLang] || {}, key) || Object.prototype.hasOwnProperty.call(DICT.en, key))) {
        el.innerHTML = t(key);
      }
    });

    document.querySelectorAll("[data-lang-toggle]").forEach(function (btn) {
      btn.textContent = t("lang.btn");
      btn.setAttribute("aria-label", t("lang.aria"));
    });
  }

  function setLang(lang) {
    if (lang !== "en" && lang !== "zh") return;
    currentLang = lang;
    try {
      window.localStorage.setItem(STORAGE_KEY, lang);
    } catch (_err) {
      // Ignore storage errors
    }
    applyDom();
    listeners.forEach(function (fn) {
      try {
        fn(currentLang);
      } catch (_err) {
        // Ignore listener errors
      }
    });
  }

  function toggleLang() {
    setLang(currentLang === "en" ? "zh" : "en");
  }

  function init() {
    document.querySelectorAll("[data-lang-toggle]").forEach(function (btn) {
      btn.addEventListener("click", toggleLang);
    });
    applyDom();
  }

  window.SourceLintI18n = {
    getLang: function () {
      return currentLang;
    },
    setLang: setLang,
    toggleLang: toggleLang,
    t: t,
    onChange: function (fn) {
      if (typeof fn === "function") listeners.push(fn);
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
