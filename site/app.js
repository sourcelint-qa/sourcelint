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

  document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var selector = btn.getAttribute("data-copy-target");
      var target = selector ? document.querySelector(selector) : null;
      if (!target) return;

      var text = target.getAttribute("data-copy-text") || target.textContent.trim();
      var done = function () {
        btn.textContent = tr("qs.copied", "Copied");
        btn.setAttribute("data-copied", "true");
        window.setTimeout(function () {
          btn.textContent = tr("qs.copy", "Copy");
          btn.removeAttribute("data-copied");
        }, 1800);
      };

      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {
          fallbackCopy(text);
          done();
        });
      } else {
        fallbackCopy(text);
        done();
      }
    });
  });
})();
