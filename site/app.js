/* Minimal vanilla JS for copy-to-clipboard buttons. No tracking, no network calls. */
(function () {
  "use strict";

  function tr(key, fallback) {
    return window.SourceLintI18n ? window.SourceLintI18n.t(key) : fallback;
  }

  function fallbackCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "absolute";
    area.style.left = "-9999px";
    document.body.appendChild(area);
    area.select();
    try {
      document.execCommand("copy");
    } catch (_err) {
      // Clipboard unavailable; leave text selectable for manual copy.
    }
    document.body.removeChild(area);
  }

  function copyText(text, onDone) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(onDone, function () {
        fallbackCopy(text);
        onDone();
      });
    } else {
      fallbackCopy(text);
      onDone();
    }
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var selector = btn.getAttribute("data-copy-target");
      var target = selector ? document.querySelector(selector) : null;
      if (!target) return;

      var origKey = btn.getAttribute("data-i18n") || "qs.copy";
      var origLabel = btn.textContent;
      var text = target.getAttribute("data-copy-text") || target.textContent.trim();
      var done = function () {
        btn.textContent = tr("qs.copied", "Copied");
        btn.setAttribute("data-copied", "true");
        window.setTimeout(function () {
          btn.textContent = tr(origKey, origLabel);
          btn.removeAttribute("data-copied");
        }, 1800);
      };
      copyText(text, done);
    });
  });

  // Expert Review Inquiry Form (optional endpoint POST or mailto + copy fallback)
  var form = document.getElementById("expert-review-form");
  if (form) {
    var statusEl = document.getElementById("inquiry-status");
    var copyInqBtn = document.getElementById("copy-inquiry-btn");
    var emailEl = document.getElementById("review-email-addr");
    var reviewEmail = emailEl ? emailEl.textContent.trim() : "review@sourcelint.com";

    function buildInquiry() {
      var journal = (document.getElementById("inq-journal") || {}).value || "Not specified";
      var timeline = (document.getElementById("inq-timeline") || {}).value || "Not specified";
      var workbooks = (document.getElementById("inq-workbooks") || {}).value || "Not specified";
      var sender = ((document.getElementById("inq-email") || {}).value || "").trim();
      var notes = ((document.getElementById("inq-notes") || {}).value || "").trim();
      var subject = "SourceLint Pre-submission Review Inquiry (" + journal + ")";
      var lines = [
        "Hello SourceLint Review Team,",
        "",
        "Target journal: " + journal,
        "Submission timeline: " + timeline,
        "Approximate Source Data workbooks: " + workbooks,
      ];
      if (sender) lines.push("Reply-to email: " + sender);
      if (notes) lines.push("", "Notes:", notes);
      lines.push("", "(No raw data attached in this initial inquiry.)");
      return {
        subject: subject,
        body: lines.join("\n"),
        payload: {
          journal: journal,
          timeline: timeline,
          workbooks: workbooks,
          email: sender,
          notes: notes,
        },
      };
    }

    function showStatus(msg, isError) {
      if (!statusEl) return;
      statusEl.textContent = msg;
      statusEl.className = "inquiry-status" + (isError ? " is-error" : "");
      statusEl.hidden = false;
    }

    if (copyInqBtn) {
      copyInqBtn.addEventListener("click", function () {
        var inq = buildInquiry();
        var full = "To: " + reviewEmail + "\nSubject: " + inq.subject + "\n\n" + inq.body;
        copyText(full, function () {
          showStatus(tr("review.status.copied", "Inquiry text copied — paste into any email client and send to " + reviewEmail + "."), false);
        });
      });
    }

    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var inq = buildInquiry();
      var endpoint = (form.getAttribute("data-form-endpoint") || "").trim();
      if (endpoint) {
        showStatus(tr("review.status.sending", "Sending inquiry..."), false);
        fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(inq.payload),
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error("HTTP " + resp.status);
            showStatus(tr("review.status.sent", "Inquiry sent! We typically reply within 24–48 hours."), false);
            form.reset();
          })
          .catch(function () {
            showStatus(
              tr("review.status.err", "Could not submit automatically — click 'Copy Inquiry Text' or email " + reviewEmail + " directly."),
              true
            );
          });
      } else {
        var mailto =
          "mailto:" +
          encodeURIComponent(reviewEmail) +
          "?subject=" +
          encodeURIComponent(inq.subject) +
          "&body=" +
          encodeURIComponent(inq.body);
        window.location.href = mailto;
        showStatus(
          tr("review.status.mailto", "Opening your local mail client for " + reviewEmail + ". No mail app? Click 'Copy Inquiry Text' above."),
          false
        );
      }
    });
  }
})();
