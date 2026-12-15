/* A choice among a few, made like the sidebar menu and the Appearance control (Liquid Glass):
   - A clear glass lens sits over the chosen one. It moves on spring physics (speed, weight, a little stretch as it
     speeds up, a little overshoot), as the sidebar's lens does; in Chrome and Edge it bends what is under it.
   - Press and it swells; drag and it follows the pointer (or finger) along the choices; let go and it drops onto the
     nearest one, which is then chosen. A tap, the arrow keys, Home, End and Enter work too.
   The choices may be of different widths: the lens takes the width of the one it is over, and between two it is in
   between, so it grows and shrinks smoothly as it is dragged across (it once took the nearest one's width at once,
   and jumped, or rattled, halfway from a short word to a long one). While dragged, the choice under the finger is
   lit: that is where it lands when let go.
     RSSegment.attach(box, { attr: "data-view", lens: ".cv-lens", value: "both", onChoose: function (value) {} })
       -> { set(value): show a choice made elsewhere, refresh(): put the lens back in place (after the box was hidden) }
   (theme.js does the same for Appearance, on its own.) */
(function () {
  "use strict";
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };

  function attach(box, opts) {
    opts = opts || {};
    var attr = opts.attr || "data-value";
    var lens = box.querySelector(opts.lens || ".seg-lens");
    var buttons = Array.prototype.slice.call(box.querySelectorAll("[" + attr + "]"));
    var values = buttons.map(function (b) { return b.getAttribute(attr); });
    var n = buttons.length;
    if (!lens || !n) return null;
    var X = new Spring(0), WD = new Spring(0), SX = new Spring(1), SY = new Spring(1), LIFT = new Spring(0);
    var raf = 0, last = 0, start = null, dragging = false, swallowClick = false, current = 0, speed = 0, under = -1;
    var DRAG_K = 560, DRAG_C = 2 * Math.sqrt(560);      // following the finger: close behind it, never swinging past

    function seg(i) {           // the centre and width of a choice, inside the control
      var b = buttons[i];
      return { x: b.offsetLeft + b.offsetWidth / 2, w: b.offsetWidth };
    }
    function nearest(x) {
      var best = 0, bd = 1e9;
      for (var i = 0; i < n; i++) { var d = Math.abs(seg(i).x - x); if (d < bd) { bd = d; best = i; } }
      return best;
    }
    // the lens's width where it is: a choice's own width over it, and in between two, in between their widths
    function widthAt(x) {
      var a = seg(0);
      if (x <= a.x) return a.w;
      for (var i = 1; i < n; i++) {
        var b = seg(i);
        if (x <= b.x) return a.w + (b.w - a.w) * ((x - a.x) / ((b.x - a.x) || 1));
        a = b;
      }
      return a.w;
    }
    function light(i) {                     // while dragged: the choice under the finger, where the lens will land
      if (i === under) return;
      if (under >= 0 && buttons[under]) buttons[under].removeAttribute("data-under");
      under = i;
      if (i >= 0) buttons[i].setAttribute("data-under", "");
    }
    function paint() {
      // stretch with speed (smoothed: a pointer moves in steps, and the raw speed made the lens shiver), swell when held
      var st = Math.min(speed / 1200, 0.35), up = 1 + 0.12 * LIFT.v, w = Math.max(0, WD.v);
      lens.style.width = w.toFixed(2) + "px";
      lens.style.transform = "translateX(" + (X.v - w / 2).toFixed(2) + "px) scale(" +
        Math.max(0.3, SX.v * (1 + st * 0.6) * up).toFixed(4) + "," + Math.max(0.3, SY.v * (1 - st * 0.3) * up).toFixed(4) + ")";
    }
    function tick(now) {
      var dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
      var k = dragging ? DRAG_K : 260, c = dragging ? DRAG_C : 22;
      for (var m = Math.max(1, Math.round(dt / 0.004)), h = dt / m; m--;) {
        if (dragging) WD.to = widthAt(X.v);                            // its width goes with where it is
        X.step(k, c, h); WD.step(k, dragging ? DRAG_C : 24, h);
        SX.step(260, 24, h); SY.step(260, 24, h); LIFT.step(420, 26, h);
      }
      speed += (Math.abs(X.s) - speed) * Math.min(1, dt * 14);
      paint();
      if (!dragging && X.still(0.05) && WD.still(0.05) && SX.still(0.002) && SY.still(0.002) && LIFT.still(0.002)) {
        X.v = X.to; X.s = 0; WD.v = WD.to; WD.s = 0; SX.v = SY.v = 1; LIFT.v = LIFT.to; speed = 0; paint(); raf = 0; return;
      }
      raf = requestAnimationFrame(tick);
    }
    function run() {
      if (calm) { X.v = X.to; WD.v = WD.to; SX.v = SY.v = 1; LIFT.v = 0; speed = 0; paint(); return; }
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
    }
    function aim(i) { var s = seg(i); X.to = s.x; WD.to = s.w; run(); }
    function place(i) { var s = seg(i); X.v = X.to = s.x; X.s = 0; WD.v = WD.to = s.w; WD.s = 0; paint(); }   // there at once
    function mark(i) {
      current = i;
      buttons.forEach(function (b, j) {
        b.setAttribute("aria-checked", j === i ? "true" : "false");
        b.tabIndex = j === i ? 0 : -1;
      });
    }
    function choose(i) {
      if (i < 0 || i >= n) return;
      var changed = i !== current;
      mark(i); aim(i);
      if (changed && opts.onChoose) opts.onChoose(values[i], i);
    }

    var i0 = Math.max(0, values.indexOf(opts.value));
    mark(i0); place(i0);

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
      var r = box.getBoundingClientRect();
      X.to = Math.min(Math.max(e.clientX - r.left, seg(0).x), seg(n - 1).x);
      light(nearest(X.to));
      run();
    });
    function release(e) {
      if (!start || (e && e.pointerId !== start.id)) return;
      // a drag lands on the choice under the finger (the lens is just behind it, and on a quick let-go it once
      // went back to the one it was still over)
      var wasDrag = dragging, i = wasDrag ? nearest(X.to) : start.i;
      dragging = false; start = null; LIFT.to = 0; box.classList.remove("dragging"); light(-1);
      swallowClick = true; setTimeout(function () { swallowClick = false; }, 0);   // the click that follows is ours
      if (e && e.type === "pointercancel") { aim(current); return; }
      choose(i);
    }
    box.addEventListener("pointerup", release);
    box.addEventListener("pointercancel", release);
    box.addEventListener("lostpointercapture", function (e) { if (start) release({ pointerId: e.pointerId, type: "pointerup" }); });
    // Enter or Space on a focused choice (the pointer is handled above)
    box.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[" + attr + "]");
      if (!b || swallowClick) return;
      choose(buttons.indexOf(b));
    });
    // the arrow keys move along the choices, as in any radio group; Home and End go to the ends
    box.addEventListener("keydown", function (e) {
      var i = current;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") i = Math.min(n - 1, i + 1);
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") i = Math.max(0, i - 1);
      else if (e.key === "Home") i = 0;
      else if (e.key === "End") i = n - 1;
      else return;
      e.preventDefault();
      choose(i); buttons[i].focus();
    });
    // the layout changed (the window, the fonts, or the box was hidden and is shown): keep the lens on its choice,
    // and one on its way goes on to where that choice is now
    function keep() {
      if (dragging || start) return;
      if (raf) { var s = seg(current); X.to = s.x; WD.to = s.w; } else place(current);
    }
    if (window.ResizeObserver) new ResizeObserver(keep).observe(box);

    return {
      set: function (v) { var i = values.indexOf(v); if (i < 0 || i === current) return; mark(i); if (!dragging && !start) aim(i); },
      refresh: keep,
      value: function () { return values[current]; }
    };
  }

  window.RSSegment = { attach: attach };
})();
