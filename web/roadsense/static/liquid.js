/* Glass that melts, as Liquid Glass does on Apple's (iOS 26): where two pieces of glass part, a neck of the same glass
   holds them together for a moment, thins, and breaks; where two meet, it forms and pulls them into one. The Dynamic
   Island splitting off a second bubble, or a menu leaving the button it came from, are Apple's own examples.

   RSLiquid.neck(a, b, k): the outline (an SVG path) of the neck between two boxes ({left, top, right, bottom}, in any
   one set of coordinates), k from 0 (none) to 1 (as thick as it gets). It joins the two along the sides that face
   each other, with a curved meniscus where it meets each, and pinches in the middle; under about k = .1 it has
   broken. One above the other or side by side, whichever way they sit.

   RSLiquid.layer(className, parent): a piece of glass that is drawn only where necks are (a clip-path), and only
   while there are any. Its look (the same glass as what it joins) comes from its class in style.css. Its box is kept
   to the necks' own size, so the browser frosts only that much of the page behind it.
     layer.draw([{ a, b, k }, ...])   boxes in viewport coordinates (in its parent's, for one placed in a parent)
     layer.hide()

   RSLiquid.ease(t): how a neck thins as two pieces part (0..1 in, 1..0 out), quick at first and slow to snap. */
(function () {
  "use strict";
  function n(v) { return Math.round(v * 10) / 10; }

  // the neck between a (above) and b (below); with `swap`, x and y are read the other way round (side by side)
  function vertical(a, b, k, swap) {
    var l = Math.max(a.left, b.left), r = Math.min(a.right, b.right);
    var gap = b.top - a.bottom;
    if (r - l < 6 || gap < 1) return "";
    var span = Math.min(r - l, Math.max(18, Math.min(a.right - a.left, b.right - b.left) * 0.42));
    var c = (l + r) / 2, half = span / 2;
    var pinch = half * 0.9 * Math.pow(Math.max(0, Math.min(1, k)), 0.85);
    if (pinch < 0.7) return "";                                   // (broken)
    var flare = Math.min(14, half * 0.7) * Math.min(1, k * 1.2), e = 2;
    var y0 = a.bottom, y1 = b.top, ym = (y0 + y1) / 2, bend = gap * 0.34;
    var L = c - half - flare, R = c + half + flare, li = c - half + flare * 0.2, ri = c + half - flare * 0.2;
    var pts = [
      "M", L, y0 - e, "L", L, y0,
      "C", li, y0, c - pinch, ym - bend, c - pinch, ym,
      "C", c - pinch, ym + bend, li, y1, L, y1,
      "L", L, y1 + e, "L", R, y1 + e, "L", R, y1,
      "C", ri, y1, c + pinch, ym + bend, c + pinch, ym,
      "C", c + pinch, ym - bend, ri, y0, R, y0,
      "L", R, y0 - e, "Z"
    ];
    var out = [], i = 0;
    while (i < pts.length) {
      var t = pts[i++];
      if (t === "Z") { out.push("Z"); continue; }
      var count = t === "C" ? 3 : 1, seg = [t];
      for (var j = 0; j < count; j++) {
        var x = pts[i++], y = pts[i++];
        seg.push(swap ? n(y) + "," + n(x) : n(x) + "," + n(y));
      }
      out.push(seg.join(" "));
    }
    return out.join(" ");
  }
  function flip(r) { return { left: r.top, top: r.left, right: r.bottom, bottom: r.right }; }

  function neck(a, b, k) {
    if (!a || !b || !(k > 0.02)) return "";
    var ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
    var oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (ox >= oy) return a.top <= b.top ? vertical(a, b, k, false) : vertical(b, a, k, false);
    return a.left <= b.left ? vertical(flip(a), flip(b), k, true) : vertical(flip(b), flip(a), k, true);
  }

  function layer(className, parent) {
    var el = document.createElement("div");
    el.className = "lq-neck" + (className ? " " + className : "");
    el.setAttribute("aria-hidden", "true");
    el.style.display = "none";
    (parent || document.body).appendChild(el);
    var on = false;
    function hide() { if (on) { on = false; el.style.display = "none"; el.style.clipPath = ""; } }
    function draw(items) {
      var parts = [], box = null;
      (items || []).forEach(function (it) {
        if (!it || !(it.k > 0.02)) return;
        var a = it.a, b = it.b;
        var l = Math.min(a.left, b.left), t = Math.min(a.top, b.top), r = Math.max(a.right, b.right), btm = Math.max(a.bottom, b.bottom);
        box = box ? { left: Math.min(box.left, l), top: Math.min(box.top, t), right: Math.max(box.right, r), bottom: Math.max(box.bottom, btm) }
                  : { left: l, top: t, right: r, bottom: btm };
        parts.push(it);
      });
      if (!parts.length) { hide(); return; }
      var x0 = Math.floor(box.left), y0 = Math.floor(box.top);
      var d = parts.map(function (it) {
        var shift = function (q) { return { left: q.left - x0, top: q.top - y0, right: q.right - x0, bottom: q.bottom - y0 }; };
        return neck(shift(it.a), shift(it.b), it.k);
      }).filter(Boolean).join(" ");
      if (!d) { hide(); return; }
      var st = el.style;
      st.left = x0 + "px"; st.top = y0 + "px";
      st.width = Math.ceil(box.right - x0) + "px"; st.height = Math.ceil(box.bottom - y0) + "px";
      st.clipPath = "path('" + d + "')";
      if (!on) { on = true; st.display = "block"; }
    }
    return { el: el, draw: draw, hide: hide };
  }

  function ease(t) { t = Math.max(0, Math.min(1, t)); return 1 - Math.pow(t, 1.6); }

  window.RSLiquid = { neck: neck, layer: layer, ease: ease };
})();
