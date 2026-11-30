/* On/off switches of liquid glass, moved by the same spring physics as the sidebar lens.
   Press: the knob lifts into a clear glass lens. Drag: it follows the pointer (and stretches with its speed) while
   the green fills in behind it. Let go: it springs to the nearer side, or the side it was flicked to. A tap, the
   label's text, or the Space key toggles it with the same lift. The real checkbox stays in the form (hidden), so
   saving works exactly as before, and without this script the page still shows a plain checkbox. */
(function () {
  "use strict";
  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function enhance(input) {
    if (input.getAttribute("data-switch")) return;
    input.setAttribute("data-switch", "1");
    input.setAttribute("role", "switch");
    input.classList.add("sw-input");
    var sw = document.createElement("span");
    sw.className = "sw";
    sw.setAttribute("aria-hidden", "true");
    sw.innerHTML = '<span class="sw-fill"></span><span class="sw-knob"></span>';
    input.insertAdjacentElement("afterend", sw);
    var knob = sw.querySelector(".sw-knob");

    var P = new Spring(input.checked ? 1 : 0);      // 0 = off, 1 = on
    var LIFT = new Spring(0);                        // 0 = resting knob, 1 = glass lens
    var raf = 0, last = 0, drag = null, lastTap = 0;

    function travel() { return Math.max(1, sw.clientWidth - knob.offsetWidth - 4); }
    function paint() {
      var p = Math.min(1.08, Math.max(-0.08, P.v)), l = Math.max(0, LIFT.v);
      var speed = Math.min(1, Math.abs(P.s) / 9);                     // a fast move stretches the lens a little
      sw.style.setProperty("--p", Math.min(1, Math.max(0, P.v)).toFixed(4));
      sw.style.setProperty("--lift", l.toFixed(4));
      knob.style.transform = "translateX(" + (p * travel()).toFixed(2) + "px) scale(" +
        (1 + 0.42 * l + 0.16 * speed).toFixed(4) + "," + (1 + 0.28 * l - 0.06 * speed).toFixed(4) + ")";
    }
    function run() {
      if (raf) return;
      last = performance.now();
      var tick = function (now) {
        var dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
        var held = !!drag;
        for (var n = Math.max(1, Math.round(dt / 0.004)), h = dt / n; n--;) {
          if (held) P.step(1600, 80, h); else P.step(reduce ? 900 : 420, reduce ? 60 : 26, h);   // follows the pointer / springs home
          LIFT.step(420, 26, h);
        }
        paint();
        if (!held && P.still(0.001) && LIFT.still(0.002)) { raf = 0; P.v = P.to; LIFT.v = LIFT.to; paint(); return; }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }
    function settle(on, quiet) {
      P.to = on ? 1 : 0;
      if (input.checked !== on) {
        input.checked = on;
        if (!quiet) input.dispatchEvent(new Event("change", { bubbles: true }));
      }
      run();
    }
    function blip() {                                // a tap lifts the lens for a moment, like Apple's
      LIFT.to = 1; run();
      setTimeout(function () { if (!drag) { LIFT.to = 0; run(); } }, 150);
    }

    sw.addEventListener("pointerdown", function (e) {
      if (e.button) return;                          // left button (or a finger) only
      e.preventDefault();
      try { sw.setPointerCapture(e.pointerId); } catch (err) {}
      drag = { id: e.pointerId, x: e.clientX, p: P.v, moved: false, vx: 0, t: performance.now(), px: e.clientX };
      LIFT.to = 1; P.to = P.v; run();
    });
    sw.addEventListener("pointermove", function (e) {
      if (!drag || e.pointerId !== drag.id) return;
      var dx = e.clientX - drag.x;
      if (Math.abs(dx) > 3) drag.moved = true;
      var now = performance.now(), dt = Math.max(1, now - drag.t);
      drag.vx = 0.7 * drag.vx + 0.3 * ((e.clientX - drag.px) / dt);   // px per ms, smoothed
      drag.t = now; drag.px = e.clientX;
      var p = drag.p + dx / travel();
      P.to = p < 0 ? p * 0.25 : p > 1 ? 1 + (p - 1) * 0.25 : p;      // rubber band past the ends
      run();
    });
    function release(e) {
      if (!drag || (e && e.pointerId !== drag.id)) return;
      var d = drag; drag = null;
      LIFT.to = 0;
      if (e && e.type === "pointercancel") { settle(input.checked); return; }
      if (!d.moved) { lastTap = performance.now(); settle(!input.checked); return; }
      var on = Math.abs(d.vx) > 0.35 ? d.vx > 0 : P.to > 0.5;       // a flick decides; otherwise the nearer side
      settle(on);
    }
    sw.addEventListener("pointerup", release);
    sw.addEventListener("pointercancel", release);
    sw.addEventListener("lostpointercapture", function (e) { if (drag) release({ pointerId: e.pointerId, type: "pointerup" }); });
    // the switch handles its own clicks: the label must not toggle the box a second time
    sw.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); });
    // the label's text, or Space on the focused switch: the box changes, the knob follows with a lift
    input.addEventListener("change", function () {
      if (drag || performance.now() - lastTap < 50) return;
      if ((input.checked ? 1 : 0) !== P.to) { blip(); P.to = input.checked ? 1 : 0; run(); }
    });
    var form = input.form;
    if (form) form.addEventListener("reset", function () { setTimeout(function () { P.to = input.checked ? 1 : 0; run(); }, 0); });
    paint();
  }

  function init() {
    var list = document.querySelectorAll(".check input[type=checkbox]");
    for (var i = 0; i < list.length; i++) enhance(list[i]);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
