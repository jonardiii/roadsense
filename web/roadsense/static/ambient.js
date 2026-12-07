/* The background, as Apple Music does it (style.css: "the ambient background").
   1. On a violation, the drifting colour behind the page is taken from its evidence photo, the way Apple Music takes
      it from the album cover: the photo is shrunk to a few hundred dots, the main colours are picked out, made soft
      enough to sit behind text, and each is put in the corner of the screen nearest where it is in the photo.
   2. The light under the pointer: the panel you point at glows faintly where the pointer is.
   3. Nothing moves while the tab is hidden. */
(function () {
  var d = document.documentElement;
  var KEYS = ["--amb1", "--amb2", "--amb3", "--amb4"];

  // ---------- 3. a hidden tab: the colour stops drifting ----------
  function still() { d.classList.toggle("amb-still", document.hidden); }
  document.addEventListener("visibilitychange", still); still();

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
  var palette = null;
  function paint() {
    if (!palette) return;
    var dark = d.getAttribute("data-theme") === "dark";
    palette.forEach(function (p, i) {
      // soft enough to sit behind text: light pastel on light, deep and glowing on dark
      var s = p.s < 0.16 ? p.s : Math.min(0.95, Math.max(0.45, p.s * 1.25));
      var l = dark ? Math.min(0.54, Math.max(0.38, p.l)) : Math.min(0.76, Math.max(0.58, p.l));
      var c = toRgb(p.h, s, l), a = dark ? (i === 0 ? 0.42 : 0.34) : (i === 0 ? 0.34 : 0.27);
      d.style.setProperty(KEYS[i], "rgb(" + c.join(" ") + " / " + a + ")");
    });
    // the pointer light takes the photo's main colour (in dark mode it stays white, which reads best on dark glass)
    var m = palette[0], mc = toRgb(m.h, Math.min(0.9, Math.max(0.5, m.s)), 0.5);
    if (dark) d.style.removeProperty("--amb-glow"); else d.style.setProperty("--amb-glow", mc.join(" "));
  }
  document.addEventListener("rs-theme", paint);
  function fromPhoto() {
    var img = document.querySelector(".evidence img.zoomable");
    if (!img) return;
    var key = "roadsense-amb:" + (img.getAttribute("src") || "");
    try { var kept = JSON.parse(sessionStorage.getItem(key) || "null"); if (kept && kept.length === 4) { palette = kept; paint(); return; } } catch (e) {}
    var go = function () {
      if (!img.naturalWidth) return;
      try { palette = place(pick(img)); } catch (e) { return; }      // (a photo from elsewhere cannot be read: keep the default)
      try { sessionStorage.setItem(key, JSON.stringify(palette)); } catch (e) {}
      paint();
    };
    if (img.complete) go(); else img.addEventListener("load", go, { once: true });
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
