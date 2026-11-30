/* The undo bar (templates/_undo.html): springs up from the bottom and sinks away when its time is up. Pressing Undo
   (or Ctrl+Z / Cmd+Z) turns its label into the spinning activity indicator while the page brings everything back.
   And when the page comes back after an Undo, the rows that returned slide back into their places. */
(function () {
  "use strict";
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  function restoredRows() {
    var shell = document.querySelector(".shell[data-restored]");
    if (!shell || calm) return;
    shell.getAttribute("data-restored").split(" ").forEach(function (key, i) {
      var tr = key && document.querySelector('tr[data-row="' + key + '"]');
      if (!tr) return;
      tr.style.setProperty("--d", Math.min(i, 8) * 45 + "ms");
      tr.classList.add("rs-restored");
      setTimeout(function () { tr.classList.remove("rs-restored"); }, 1800);
    });
  }
  function init() {
    restoredRows();
    var t = document.querySelector(".undo-toast");
    if (!t) return;
    var left = parseFloat(t.getAttribute("data-left")) || 0, gone = false, timer = 0;
    function away() {
      if (gone) return; gone = true; clearTimeout(timer);
      t.classList.add("leaving");
      setTimeout(function () { t.remove(); }, 450);
    }
    timer = setTimeout(away, left * 1000);
    t.querySelector(".undo-close").addEventListener("click", away);
    var form = t.querySelector("form");
    form.addEventListener("submit", function (e) {
      if (form.classList.contains("busy")) { e.preventDefault(); return; }   // one Undo, however many clicks
      clearTimeout(timer); gone = true;
      var b = form.querySelector(".undo-btn");
      b.classList.add("ico-play");
      // the bar draws in around the Undo button and goes into it, the way the confirm card goes into the button
      // that was pressed; the button stays, spinning, until the page comes back
      if (!calm && t.animate) {
        var tr = t.getBoundingClientRect(), br = b.getBoundingClientRect(), r0 = Math.min(tr.height / 2, 999);
        var to = "inset(" + (br.top - tr.top).toFixed(1) + "px " + (tr.right - br.right).toFixed(1) + "px " +
                 (tr.bottom - br.bottom).toFixed(1) + "px " + (br.left - tr.left).toFixed(1) + "px round " + (br.height / 2).toFixed(1) + "px)";
        t.animate([{ clipPath: "inset(0px 0px 0px 0px round " + r0 + "px)" }, { clipPath: to }],
                  { duration: 420, easing: "cubic-bezier(.32, .72, 0, 1)", fill: "forwards" });
        Array.prototype.forEach.call(t.querySelectorAll(".undo-msg, .undo-close"), function (n) {
          n.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 200, easing: "ease-out", fill: "forwards" });
        });
      }
      form.classList.add("busy");
      b.setAttribute("aria-busy", "true");
    });
    document.addEventListener("keydown", function (e) {      // Ctrl+Z / Cmd+Z undoes, as everywhere else
      if (gone || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || (e.key || "").toLowerCase() !== "z") return;
      var a = document.activeElement;
      if (a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable)) return;   // typing keeps its own undo
      e.preventDefault();
      if (form.requestSubmit) form.requestSubmit(); else form.submit();
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
