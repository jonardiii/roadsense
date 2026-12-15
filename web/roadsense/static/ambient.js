/* The background, made the way Apple Music makes its Now Playing background (style.css, base.html).
   1. On a violation, the picture behind the page is its evidence photo, blurred far out of focus, as Apple Music uses
      the album cover; elsewhere, the app's own soft colours. A new picture fades in over the last page's.
   2. The light under the pointer: the panel you point at glows faintly where the pointer is.
   3. Nothing moves while the tab is hidden. */
(function () {
  var d = document.documentElement;

  // ---------- 3. a hidden tab: the colour stops drifting ----------
  function still() { d.classList.toggle("amb-still", document.hidden); }
  document.addEventListener("visibilitychange", still); still();
  // ... and so does a page left alone for a while: every pane of glass over the moving colour is drawn again on every
  // frame while it moves, which kept the graphics card busy for a page nobody was looking at. The first move of the
  // pointer, a key or a scroll sets it going again, from where it stopped.
  var idleTimer = 0, IDLE_MS = 25000, woke = 0;
  function awake() {
    if (d.classList.contains("amb-idle")) d.classList.remove("amb-idle");
    var now = Date.now();
    if (now - woke < 1000) return;                   // (the pointer moves many times a second: once a second is plenty)
    woke = now; clearTimeout(idleTimer);
    idleTimer = setTimeout(function () { d.classList.add("amb-idle"); }, IDLE_MS);
  }
  ["pointermove", "pointerdown", "keydown", "wheel", "touchstart", "scroll"].forEach(function (t) {
    window.addEventListener(t, awake, { passive: true, capture: true });
  });
  awake();

  // ---------- 1. the colours of the evidence photo ----------
  function toHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    var mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, h = 0, s = 0, c = mx - mn;
    if (c) {
      s = c / (1 - Math.abs(2 * l - 1));
      h = mx === r ? ((g - b) / c + 6) % 6 : mx === g ? (b - r) / c + 2 : (r - g) / c + 4;
      h /= 6;
    }
    return [h, s, l];
  }
  function toRgb(h, s, l) {
    var c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs((h * 6) % 2 - 1)), m = l - c / 2, r = 0, g = 0, b = 0, k = Math.floor(h * 6) % 6;
    if (k === 0) { r = c; g = x; } else if (k === 1) { r = x; g = c; } else if (k === 2) { g = c; b = x; }
    else if (k === 3) { g = x; b = c; } else if (k === 4) { r = x; b = c; } else { r = c; b = x; }
    return [Math.round((r + m) * 255), Math.round((g + m) * 255), Math.round((b + m) * 255)];
  }
  // the main colours of a picture, each with where it mostly sits (x, y from 0 to 1)
  function pick(img) {
    var n = 40, c = document.createElement("canvas"); c.width = n; c.height = n;
    var g = c.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0, n, n);
    var px = g.getImageData(0, 0, n, n).data, bins = [], grey = { w: 0, h: 0, s: 0, l: 0, x: 0, y: 0 }, total = 0;
    for (var b = 0; b < 12; b++) bins.push({ w: 0, hx: 0, hy: 0, s: 0, l: 0, x: 0, y: 0 });
    for (var i = 0; i < px.length; i += 4) {
      var hsl = toHsl(px[i], px[i + 1], px[i + 2]), x = (i / 4 % n) / (n - 1), y = Math.floor(i / 4 / n) / (n - 1);
      if (hsl[2] < 0.07 || hsl[2] > 0.96) continue;               // (black and white say nothing about the colour)
      if (hsl[1] < 0.16) { grey.w += 1; grey.l += hsl[2]; grey.x += x; grey.y += y; continue; }
      var w = hsl[1] * (1 - Math.abs(hsl[2] - 0.5)), bin = bins[Math.floor(hsl[0] * 12) % 12];
      // hue is a circle: averaged as a direction, so reds either side of 0 do not average to cyan
      bin.w += w; bin.hx += w * Math.cos(hsl[0] * 2 * Math.PI); bin.hy += w * Math.sin(hsl[0] * 2 * Math.PI);
      bin.s += w * hsl[1]; bin.l += w * hsl[2]; bin.x += w * x; bin.y += w * y; total += w;
    }
    var out = bins.filter(function (q) { return q.w > total * 0.05; })
      .sort(function (a, b2) { return b2.w - a.w; }).slice(0, 4)
      .map(function (q) {
        var h = Math.atan2(q.hy, q.hx) / (2 * Math.PI); if (h < 0) h += 1;
        return { h: h, s: q.s / q.w, l: q.l / q.w, x: q.x / q.w, y: q.y / q.w };
      });
    if (!out.length) {                                                // a grey photo (a street at dusk): soft greys
      var gl = grey.w ? grey.l / grey.w : 0.5;
      out.push({ h: 0.6, s: 0.08, l: gl, x: grey.w ? grey.x / grey.w : 0.5, y: grey.w ? grey.y / grey.w : 0.5 });
    }
    // fewer than four colours: the rest are neighbours of the ones there are, as Apple Music does with a plain cover
    var base = out.length, shifts = [0.06, -0.06, 0.12];
    for (var k = 0; out.length < 4; k++) {
      var p = out[k % base];
      out.push({ h: (p.h + shifts[k % 3] + 1) % 1, s: p.s, l: Math.min(0.85, p.l + (k % 2 ? -0.08 : 0.1)), x: 1 - p.x, y: 1 - p.y });
    }
    return out;
  }
  // each colour into the corner nearest where it sits in the photo (top left, top right, bottom right, bottom left)
  function place(cols) {
    var corners = [[0, 0], [1, 0], [1, 1], [0, 1]], left = cols.slice(), out = [];
    corners.forEach(function (cn, idx) {
      var best = 0, bd = 1e9;
      left.forEach(function (c, j) { var dd = (c.x - cn[0]) * (c.x - cn[0]) + (c.y - cn[1]) * (c.y - cn[1]); if (dd < bd) { bd = dd; best = j; } });
      out[idx] = left.splice(best, 1)[0];
    });
    return out;
  }
  // the picture behind the app (base.html makes it): this page's own, faded in over the one the last page had
  var A = window.rsAmb, photo = null, palette = null;
  function show(f) {
    var url = f && f.url;
    if (!A || !A.photo || !url || url === A.now) return;
    try { sessionStorage.setItem(A.key(), url); sessionStorage.setItem(A.key() + "-avg", f.avg); } catch (e) {}
    var first = !A.now;
    A.now = url;
    var sets = A.el.querySelectorAll(".amb-set"), last = sets[sets.length - 1];
    if (first) {                                     // nothing behind yet: the photo fades in over the plain background
      last.style.setProperty("--amb-art", 'url("' + url + '")');
      var p0 = new Image();
      p0.onload = p0.onerror = function () {
        requestAnimationFrame(function () { requestAnimationFrame(function () { A.el.classList.add("amb-on"); A.tint(f.avg); }); });
      };
      p0.src = url;
      return;
    }
    for (var i = 0; i < sets.length - 1; i++) sets[i].remove();     // (a change still fading: let it finish at once)
    last.classList.remove("amb-next"); last.classList.add("in");
    var next = last.cloneNode(true);
    next.classList.remove("in"); next.classList.add("amb-next");
    next.style.setProperty("--amb-art", 'url("' + url + '")');
    var pic = new Image();                                           // (shown once ready to draw, so it never blinks)
    pic.onload = pic.onerror = function () {
      if (A.now !== url) return;
      A.el.appendChild(next);
      requestAnimationFrame(function () { requestAnimationFrame(function () { next.classList.add("in"); }); });
      setTimeout(function () { if (last.parentNode && next.parentNode) last.remove(); if (A.now === url) A.tint(f.avg); }, 1800);
    };
    pic.src = url;
  }
  // just left a violation: once its photo has faded away, it is taken out, so nothing is left turning
  if (A && !A.photo) A.el.addEventListener("animationend", function (e) {
    if (e.target === A.el) { A.el.classList.remove("amb-leave", "amb-on"); }
  });
  function paint() {
    if (!A) return;
    var dark = A.dark();
    if (photo) show(A.art(photo, dark));
    // the pointer light takes the photo's main colour (in dark mode it stays white, which reads best on dark glass)
    if (palette && !dark) {
      var m = palette[0], mc = toRgb(m.h, Math.min(0.9, Math.max(0.5, m.s)), 0.5);
      d.style.setProperty("--amb-glow", mc.join(" "));
    } else d.style.removeProperty("--amb-glow");
  }
  document.addEventListener("rs-theme", paint);
  function fromPhoto() {
    var img = document.querySelector(".evidence img.zoomable");
    if (!img) { paint(); return; }
    var go = function () {
      if (img.naturalWidth) {
        try { palette = place(pick(img)); photo = img; } catch (e) { photo = null; }   // (a photo that cannot be read: the app's colours)
      }
      paint();
    };
    if (img.complete) go(); else { img.addEventListener("load", go, { once: true }); img.addEventListener("error", go, { once: true }); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fromPhoto); else fromPhoto();

  // ---------- 2. the light under the pointer ----------
  var lit = null, px = 0, py = 0, queued = false;
  function move() {
    queued = false;
    var t = document.elementFromPoint(px, py), p = t && t.closest ? t.closest(".panel, .stat") : null;
    if (p && p.closest("#zv")) p = null;
    if (p !== lit) { if (lit) lit.classList.remove("lit"); lit = p; if (lit) lit.classList.add("lit"); }
    if (lit) {
      var r = lit.getBoundingClientRect();
      lit.style.setProperty("--hx", (px - r.left).toFixed(0) + "px");
      lit.style.setProperty("--hy", (py - r.top).toFixed(0) + "px");
    }
  }
  document.addEventListener("pointermove", function (e) {
    if (e.pointerType !== "mouse") return;                            // (a finger has nothing to hover with)
    px = e.clientX; py = e.clientY;
    if (!queued) { queued = true; requestAnimationFrame(move); }
  }, { passive: true });
  document.addEventListener("scroll", function () { if (lit && !queued) { queued = true; requestAnimationFrame(move); } }, { passive: true, capture: true });
  document.documentElement.addEventListener("pointerleave", function () { if (lit) { lit.classList.remove("lit"); lit = null; } });
})();
