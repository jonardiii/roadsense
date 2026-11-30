/* The Appearance control: Automatic / Light / Dark, made like the sidebar menu.
   - A clear glass lens sits over the chosen icon. It moves with spring physics (speed, weight, a little stretch as it
     speeds up, a little overshoot), exactly like the sidebar's lens; in Chrome and Edge it bends the icon under it.
   - Press and it swells; drag and it follows the pointer (or finger) along the three choices; let go and it drops
     onto the nearest one, which is then chosen. A tap, the arrow keys and Enter work too.
   - The chosen icon plays a short move: Automatic's half-moon turns over, the sun's rays spin out, the moon swings.
   The choice itself is applied by the small script at the top of base.html (window.rsTheme), so every page is drawn in
   the right appearance from its first frame. */
(function () {
  "use strict";
  var ORDER = ["auto", "light", "dark"];
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };

  function play(btn) {
    if (!btn || calm) return;
    btn.classList.remove("ico-play"); void btn.offsetWidth; btn.classList.add("ico-play");
    clearTimeout(btn._ico); btn._ico = setTimeout(function () { btn.classList.remove("ico-play"); }, 1000);
  }

  var controls = [];

  function setup(box) {
    var lens = box.querySelector(".ap-lens");
    var buttons = Array.prototype.slice.call(box.querySelectorAll("[data-theme-set]"));
    if (!lens || buttons.length !== 3) return;
    box.hidden = false;
    var X = new Spring(0), SX = new Spring(1), SY = new Spring(1), LIFT = new Spring(0);
    var width = 0, raf = 0, last = 0, start = null, dragging = false, swallowClick = false;

    function seg(i) {           // the centre and width of a choice, inside the control
      var b = buttons[i];
      return { x: b.offsetLeft + b.offsetWidth / 2, w: b.offsetWidth };
    }
    function nearest(x) {
      var best = 0, bd = 1e9;
      for (var i = 0; i < 3; i++) { var d = Math.abs(seg(i).x - x); if (d < bd) { bd = d; best = i; } }
      return best;
    }
    function paint() {
      var st = Math.min(Math.abs(X.s) / 1200, 0.35), up = 1 + 0.14 * LIFT.v;      // stretch with speed, swell when held
      lens.style.width = width + "px";
      lens.style.transform = "translateX(" + (X.v - width / 2).toFixed(2) + "px) scale(" +
        Math.max(0.3, SX.v * (1 + st) * up).toFixed(4) + "," + Math.max(0.3, SY.v * (1 - st * 0.3) * up).toFixed(4) + ")";
    }
    function tick(now) {
      var dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
      var k = dragging ? 560 : 260, c = dragging ? 36 : 22;            // tighter while it follows the pointer
      for (var n = Math.max(1, Math.round(dt / 0.004)), h = dt / n; n--;) {
        X.step(k, c, h); SX.step(260, 24, h); SY.step(260, 24, h); LIFT.step(420, 26, h);
      }
      paint();
      if (!dragging && X.still(0.05) && SX.still(0.002) && SY.still(0.002) && LIFT.still(0.002)) {
        X.v = X.to; X.s = 0; SX.v = SY.v = 1; LIFT.v = LIFT.to; paint(); raf = 0; return;
      }
      raf = requestAnimationFrame(tick);
    }
    function run() {
      if (calm) { X.v = X.to; SX.v = SY.v = 1; LIFT.v = 0; paint(); return; }
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
    }
    function aim(i) { var s = seg(i); X.to = s.x; width = s.w; run(); }
    function mark(p) {
      buttons.forEach(function (b) {
        var on = b.getAttribute("data-theme-set") === p;
        b.setAttribute("aria-checked", on ? "true" : "false");
        b.tabIndex = on ? 0 : -1;
      });
    }
    function choose(i) {
      var p = ORDER[i];
      mark(p); aim(i); play(buttons[i]);
      if (window.rsTheme.pref() !== p) {
        // the lens is already on its way; the page changes appearance as it arrives
        setTimeout(function () { window.rsTheme.set(p); }, calm ? 0 : 140);
      }
    }
    function sync() {            // the appearance changed elsewhere (the device, or the other control on the page)
      var p = window.rsTheme.pref(), i = Math.max(0, ORDER.indexOf(p));
      mark(p);
      if (!dragging && !start) aim(i);
    }

    // start on the current choice, without moving there
    var i0 = Math.max(0, ORDER.indexOf(window.rsTheme.pref())), s0 = seg(i0);
    X.v = X.to = s0.x; width = s0.w; mark(ORDER[i0]); paint();

    box.addEventListener("pointerdown", function (e) {
      if (e.button || calm) return;
      var r = box.getBoundingClientRect(), px = e.clientX - r.left;
      start = { id: e.pointerId, x: e.clientX, i: nearest(px) };
      try { box.setPointerCapture(e.pointerId); } catch (err) {}
      LIFT.to = 1; aim(start.i);                                        // the lens heads for the pressed choice at once
    });
    box.addEventListener("pointermove", function (e) {
      if (!start || e.pointerId !== start.id) return;
      if (!dragging) {
        if (Math.abs(e.clientX - start.x) < 4) return;
        dragging = true; box.classList.add("dragging");
      }
      var r = box.getBoundingClientRect(), first = seg(0).x, lastX = seg(2).x;
      X.to = Math.min(Math.max(e.clientX - r.left, first), lastX);
      width = seg(nearest(X.to)).w;
      run();
    });
    function release(e) {
      if (!start || (e && e.pointerId !== start.id)) return;
      var wasDrag = dragging, i = wasDrag ? nearest(X.v) : start.i;
      dragging = false; start = null; LIFT.to = 0; box.classList.remove("dragging");
      swallowClick = true; setTimeout(function () { swallowClick = false; }, 0);   // the click that follows is ours
      if (e && e.type === "pointercancel") { sync(); return; }
      choose(i);
    }
    box.addEventListener("pointerup", release);
    box.addEventListener("pointercancel", release);
    box.addEventListener("lostpointercapture", function (e) { if (start) release({ pointerId: e.pointerId, type: "pointerup" }); });
    // Enter or Space on a focused choice (the pointer is handled above)
    box.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[data-theme-set]");
      if (!b || swallowClick) return;
      choose(buttons.indexOf(b));
    });
    // the arrow keys move along the choices, as in any radio group
    box.addEventListener("keydown", function (e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      var b = e.target.closest && e.target.closest("[data-theme-set]");
      if (!b) return;
      e.preventDefault();
      var i = (buttons.indexOf(b) + (e.key === "ArrowRight" ? 1 : 2)) % 3;
      choose(i); buttons[i].focus();
    });
    // the layout changed (the window, or the sidebar finished opening): keep the lens on its choice
    if (window.ResizeObserver) new ResizeObserver(function () { if (!dragging && !start) { var s = seg(nearest(X.to)); X.v = X.to = s.x; width = s.w; paint(); } }).observe(box);
    controls.push(sync);
  }

  function init() {
    if (!window.rsTheme) return;
    Array.prototype.forEach.call(document.querySelectorAll(".appearance"), setup);
    document.addEventListener("rs-theme", function () { controls.forEach(function (f) { f(); }); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
