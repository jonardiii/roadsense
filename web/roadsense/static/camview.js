/* The Live Feed with both cameras side by side (the detector's live_layout "side"): All in One, Side by Side or
   Plate, chosen under the picture.
     All in One    the Wide Camera across the frame: every vehicle, its speed and its plate on it
                   (whichever camera read the plate), as with one camera and as a violation is recorded
     Side by Side  both cameras, the same size
     Plate         the Telephoto Camera (the one that reads plates) across the frame
   Only the picture in this browser changes: the detector keeps watching both cameras (speeds, tracking and plates
   go on the same whatever is chosen), and the violations are recorded All in One.
   It is the same video in every view: the frame shows the chosen part of it (object-view-box) and takes that part's
   shape. Both move on one spring, as the system's other glass does: the camera grows out of its half, or the
   picture pans across to the other camera, and a new choice midway carries on from where it is, at its speed.
   Remembered in this browser, and the same in its other windows.
     RSCamView.attach(video, picker, { onFrame: fn(api) }) -> { view(), two(), aspect(), reserve(), setShape(r),
     setSource(el) }   (onFrame: on every step, to size the frame from aspect() and reserve()) */
(function () {
  "use strict";
  var KEY = "roadsense-camera-view", VIEWS = ["all", "both", "plate"], DEFAULT = "all";
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  // a part of a picture shown as the whole: Chrome and Edge. Elsewhere both cameras stay side by side.
  var CAN = !!(window.CSS && CSS.supports && CSS.supports("object-view-box", "inset(0px 0px 0px 0px)"));

  function stored() {
    try {
      var v = localStorage.getItem(KEY);
      if (VIEWS.indexOf(v) >= 0) return v;
      var first = localStorage.getItem("roadsense-live-view");      // the first picker's choice, kept
      if (first === "both" || first === "plate") return first;
      if (first === "main") return "all";                            // (the speed camera: now All in One)
    } catch (e) {}
    return DEFAULT;
  }
  function store(v) { try { localStorage.setItem(KEY, v); } catch (e) {} }

  // Where the two cameras are in the picture: the detector puts two 16:9 tiles side by side, with a gap around and
  // between them (W = 2 tw + 3 g, H = 9/16 tw + 2 g), whatever size the stream is scaled to (the online copy too).
  function tiles(W, H) {
    var tw = (2 * W / 3 - H) * 48 / 37, g = (W - 2 * tw) / 3, th = H - 2 * g;
    if (!(tw > 0 && g >= 0 && th > 0) || Math.abs(th - tw * 9 / 16) > 0.03 * th) { tw = W / 2; g = 0; th = H; }
    return { tw: tw, g: g, th: th };
  }
  // the part a view shows, as shares of the whole picture: [left, top, width, height]
  function part(view, W, H) {
    if (view === "both") return [0, 0, 1, 1];
    var t = tiles(W, H), x = view === "plate" ? 2 * t.g + t.tw : t.g;
    return [x / W, t.g / H, t.tw / W, t.th / H];
  }
  function natural(el) { return el ? [el.videoWidth || el.naturalWidth || 0, el.videoHeight || el.naturalHeight || 0] : [0, 0]; }

  // the system's springs (segment.js, theme.js); this one critically damped, so the picture never swings past the
  // camera it goes to (it would show the gap, or the other camera): Apple's "smooth" spring, about half a second
  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  var K = 175, C = 2 * Math.sqrt(175);

  function attach(media, picker, opts) {
    opts = opts || {};
    var view = stored(), two = false, ratio = 0, src = media, seg = null, raf = 0, last = 0;
    var P = [new Spring(0), new Spring(0), new Spring(1), new Spring(1)];   // the part shown now

    function size() {                       // the picture's size: its own once known, else its shape
      var wh = natural(src);
      return wh[0] && wh[1] ? wh : [ratio || 16 / 9, 1];
    }
    function target() { var wh = size(); return two ? part(view, wh[0], wh[1]) : [0, 0, 1, 1]; }
    function paint() {
      var wh = natural(src), W = wh[0], H = wh[1];
      if (W && H) {
        if (!two) src.style.objectViewBox = "";
        else {
          var l = P[0].v * W, t = P[1].v * H, w = P[2].v * W, h = P[3].v * H;
          src.style.objectViewBox = "inset(" + [t, W - l - w, H - t - h, l].map(function (n) {
            return Math.max(0, n).toFixed(2) + "px"; }).join(" ") + ")";
        }
      }
      if (opts.onFrame) opts.onFrame(api);
    }
    function tick(now) {
      var dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
      for (var m = Math.max(1, Math.round(dt / 0.004)), h = dt / m; m--;) P.forEach(function (s) { s.step(K, C, h); });
      var still = P.every(function (s) { return Math.abs(s.v - s.to) < 0.0002 && Math.abs(s.s) < 0.004; });
      if (still) P.forEach(function (s) { s.v = s.to; s.s = 0; });
      paint();
      raf = still ? 0 : requestAnimationFrame(tick);
    }
    function go(animate) {
      var to = target();
      P.forEach(function (s, i) { s.to = to[i]; });
      if (!animate || calm || document.hidden) {
        if (raf) { cancelAnimationFrame(raf); raf = 0; }
        P.forEach(function (s) { s.v = s.to; s.s = 0; });
        paint();
        return;
      }
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
    }

    function watch(el) {
      if (!el || el._camview) return;
      el._camview = true;
      // its size known (or changed: the online copy is smaller): the same view, in its pixels
      ["loadedmetadata", "resize", "load"].forEach(function (n) { el.addEventListener(n, function () { if (el === src) go(!!raf); }); });
    }
    watch(media);

    /* ---- the picker: the sidebar's glass lens (segment.js) ---- */
    function choose(v) {
      if (VIEWS.indexOf(v) < 0 || v === view) return;
      view = v; store(v); go(true);
    }
    if (picker && window.RSSegment) {
      seg = window.RSSegment.attach(picker, { attr: "data-view", lens: ".cv-lens", value: view, onChoose: choose });
    }
    window.addEventListener("storage", function (e) {       // chosen in another window of this browser
      if (e.key !== KEY || VIEWS.indexOf(e.newValue) < 0 || e.newValue === view) return;
      view = e.newValue; if (seg) seg.set(view); go(true);
    });

    var api = {
      view: function () { return view; },
      two: function () { return two; },
      aspect: function () {                  // the shape of the part shown now (on its way, while it moves)
        var wh = size();
        return (P[2].v * wh[0]) / (P[3].v * wh[1]);
      },
      reserve: function () {                 // room kept in the window for the title and the row under the frame:
        if (!two) return 300;                // less with one camera across it, so it is as large as one camera was
        var wh = size(), one = part("all", wh[0], wh[1])[2];
        var both = one < 1 ? Math.min(1, Math.max(0, (P[2].v - one) / (1 - one))) : 1;
        return 180 + 120 * both;
      },
      setShape: function (r) {               // the stream's shape (width / height), known or remembered
        if (!r || !isFinite(r) || r <= 0) return;
        var b = CAN && r > 2.2, changed = b !== two || Math.abs(r - ratio) > 0.01;
        ratio = r;
        if (picker) picker.hidden = !b;
        if (b !== two) { two = b; if (b && seg) seg.refresh(); }
        go(!!raf && !changed);              // (a view on its way carries on)
      },
      setSource: function (el) {             // the picture-only feed (an image) in place of the video, or back
        if (!el || el === src) return;
        src.style.objectViewBox = "";
        src = el; watch(el); go(false);
      }
    };
    return api;
  }

  window.RSCamView = { attach: attach, tiles: tiles, part: part };
})();
