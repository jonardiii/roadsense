/* The Dynamic Island, as on an iPhone.
   - While something on the page plays sound you can hear (the live feed, a horn recording, a video clip, the enlarged
     video), a black island drops from the top of the window: what is playing on its left, the sound's spectrum on its
     right (low notes on the left bars, high notes on the right, moving with the sound itself: Web Audio's analyser).
     Muted, ended or silent for a moment, it folds back up.
   - Tap it: the player comes into view. Press and hold: it springs open into the expanded Live Activity, with what is
     playing, a bigger spectrum, the time (or LIVE) and play/pause. Its time bar is a scrubber, as on an
     iPhone: drag along it (or tap a place on it) and the recording follows; the bar swells while you hold it. Tap
     outside, press Esc, or tap it again to close.
   - It squishes when pressed, like all the glass (glass.js), and changes size on a spring, never in a straight line.
   - Other parts of the app use it too: window.RSIsland.face(...) shows Face ID while signing in (face.js).
   The sound keeps going to the speakers as before: the analyser only listens in on the way. A recording from another
   website cannot be listened to (the browser would silence it), so for that the island shows a calm stand-in. */
(function () {
  "use strict";
  var AC = window.AudioContext || window.webkitAudioContext;
  var SMALL = 12, BIG = 28, LOW = 55, HIGH = 10000;              // bands spaced as we hear: more low, fewer high
  var calm = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  var ctx = null, graphs = typeof WeakMap === "function" ? new WeakMap() : null;
  var current = null, island = null, raf = 0, last = 0, quietSince = 0, shown = false, big = false, hideTimer = 0;
  // after a pause the island stays a moment, as on an iPhone, so a recording handed from the page to the enlarged
  // view (or back) carries on in it instead of the island folding up and opening again
  var GRACE = 1100, graceUntil = 0;
  var mode = "media", labelled = null;                                             // "media", or "face" while Face ID runs
  var small = { bars: [], level: [] }, large = { bars: [], level: [] };
  for (var z = 0; z < SMALL; z++) small.level.push(0);
  for (z = 0; z < BIG; z++) large.level.push(0);

  // ---------- listening in ----------
  function sameSite(m) {
    var src = m.currentSrc || m.src || "";
    if (!src || src.indexOf("blob:") === 0) return true;          // (the live feed: its pieces are fetched by the page)
    try { return new URL(src, location.href).origin === location.origin; } catch (e) { return false; }
  }
  function canListen() { var u = navigator.userActivation; return !u || u.hasBeenActive; }   // after a touch only
  function bandsFor(an, n) {
    var hz = an.context.sampleRate / an.fftSize, out = [];
    for (var i = 0; i < n; i++) {
      var f0 = LOW * Math.pow(HIGH / LOW, i / n), f1 = LOW * Math.pow(HIGH / LOW, (i + 1) / n);
      var b0 = Math.max(1, Math.floor(f0 / hz)), b1 = Math.max(b0 + 1, Math.ceil(f1 / hz));
      out.push([b0, Math.min(b1, an.frequencyBinCount)]);
    }
    return out;
  }
  function graph(m) {
    if (!AC || !graphs || !sameSite(m) || !canListen()) return null;
    if (graphs.has(m)) return graphs.get(m);
    var g = null;
    try {
      if (!ctx) ctx = new AC();
      var src = ctx.createMediaElementSource(m), an = ctx.createAnalyser();
      an.fftSize = 4096; an.smoothingTimeConstant = 0.55; an.minDecibels = -95; an.maxDecibels = -20;
      src.connect(an); an.connect(ctx.destination);
      g = { an: an, freq: new Uint8Array(an.frequencyBinCount), wave: new Uint8Array(an.fftSize),
            small: bandsFor(an, SMALL), large: bandsFor(an, BIG) };
    } catch (e) { g = null; }
    graphs.set(m, g);
    return g;
  }
  function audible(m) { return m && !m.paused && !m.ended && !m.muted && m.volume > 0.001 && m.isConnected; }

  // ---------- what is playing ----------
  function what(m) {
    var page = (document.title || "").replace(/\s*\|\s*RoadSense\s*$/, "");
    // the enlarged view plays the page's own video: it keeps that video's name, so the island does not change size
    if (m.closest && m.closest("#zv")) return m.rsSource && m.rsSource !== m ? what(m.rsSource) : ["Video clip", "video", page];
    if (m.hasAttribute("data-live") || m.closest(".live-stage")) return ["Live Feed", "live", "Gate Camera"];
    // the page says what the sound is: "Horn recording" for a honking violation, "Audio recording" otherwise
    if (m.tagName === "AUDIO") return [m.getAttribute("data-isl-title") || "Audio recording", "sound", page];
    return ["Video clip", "video", page];
  }
  var GLYPH = {
    live: '<span class="isl-live"></span>',
    sound: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" fill="none"/></svg>',
    video: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="6.5" width="12.5" height="11" rx="2.6" fill="currentColor"/><path d="M16.5 10.6l4.5-2.6v8l-4.5-2.6z" fill="currentColor"/></svg>'
  };
  var ICON = {
    play: '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/></svg>',
    pause: '<svg viewBox="0 0 24 24"><rect x="6.5" y="5.5" width="4" height="13" rx="1.2" fill="currentColor"/><rect x="13.5" y="5.5" width="4" height="13" rx="1.2" fill="currentColor"/></svg>'
  };

  // ---------- the island ----------
  function bars(holder, set, n) {
    for (var i = 0; i < n; i++) {
      var b = document.createElement("i");
      b.style.setProperty("--k", (i / (n - 1)).toFixed(3));        // colour from the low end to the high end
      holder.appendChild(b); set.bars.push(b);
    }
  }
  function build() {
    if (island) return;
    island = document.createElement("div");
    island.id = "rs-island";
    island.setAttribute("role", "region"); island.setAttribute("aria-label", "Now playing");
    island.innerHTML =
      '<div class="isl-compact" aria-hidden="false"><span class="isl-lead"><span class="isl-glyph"></span><span class="isl-title"></span></span><span class="isl-wave"></span></div>' +
      '<div class="isl-expanded" aria-hidden="true">' +
        '<div class="isl-head"><span class="isl-art"></span><span class="isl-meta"><b class="isl-t1"></b><span class="isl-t2"></span></span><span class="isl-wave isl-wave-big"></span></div>' +
        '<div class="isl-prog"><span class="isl-cur">0:00</span><span class="isl-track"><span class="isl-fill"></span></span><span class="isl-dur">0:00</span></div>' +
        // play/pause only: no skip buttons (the time bar itself is dragged, and there is no next or previous recording
        // to skip to) and no mute (the player's own sound control does that; muted, the island folds up anyway)
        '<div class="isl-ctrl"><button type="button" data-a="play" class="isl-play" aria-label="Pause">' + ICON.pause + '</button></div>' +
      '</div>' +
      '<div class="isl-face" aria-live="polite"></div>';
    bars(island.querySelector(".isl-compact .isl-wave"), small, SMALL);
    bars(island.querySelector(".isl-wave-big"), large, BIG);
    // press and hold: the expanded view; a tap: the player comes into view (or, opened, the controls work)
    var hold = 0, held = false;
    island.addEventListener("pointerdown", function (e) {
      if (e.button || mode !== "media") return;
      held = false; clearTimeout(hold);
      if (!big) hold = setTimeout(function () { held = true; expand(true); }, 420);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (t) { island.addEventListener(t, function () { clearTimeout(hold); }); });
    island.addEventListener("click", function (e) {
      if (mode !== "media") return;
      if (held) { held = false; return; }
      if (big && e.target.closest(".isl-prog")) return;           // (the scrubber: dragged or tapped, see scrubber())
      var b = e.target.closest("button[data-a]");
      if (big && b) { act(b.getAttribute("data-a")); return; }
      if (big) { expand(false); return; }
      if (!current) return;
      var host = current.closest(".gplayer, .live-stage") || current;
      if (!host.closest("#zv")) host.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "center" });
    });
    island.addEventListener("contextmenu", function (e) { e.preventDefault(); });          // (a long press on a phone)
    scrubber(island.querySelector(".isl-prog"), island.querySelector(".isl-track"));
    document.addEventListener("pointerdown", function (e) { if (big && !island.contains(e.target)) expand(false); }, true);
    document.addEventListener("keydown", function (e) { if (big && e.key === "Escape") expand(false); });
    document.body.appendChild(island);
  }
  function sizeTo() {                                              // the size it springs to (compact, open or Face ID)
    if (!island) return;
    var w, h;
    if (mode === "face") { w = 150; h = 150; }
    else if (big) { w = Math.min(400, innerWidth - 24); h = 172; }
    else { var c = island.querySelector(".isl-compact"); w = Math.ceil(c.scrollWidth) + 2; h = 38; }
    island.style.width = w + "px"; island.style.height = h + "px";
    // the docked title moves under a compact island and fades under a tall one (Face ID, or opened): app.html
    if (shown) {
      document.documentElement.classList.toggle("island-tall", mode === "face" || big);
      document.documentElement.classList.toggle("island-face", mode === "face");
    }
    // where its bottom is, so notifications drop in under it rather than behind it (style.css)
    if (shown) document.documentElement.style.setProperty("--isl-bottom", (parseFloat(getComputedStyle(island).top) || 10) + h + "px");
  }
  function show() {
    build(); clearTimeout(hideTimer);
    document.documentElement.classList.add("island-on");
    if (!shown) {
      shown = true; island.classList.remove("isl-out");
      sizeTo(); void island.offsetWidth; island.classList.add("isl-on");
    } else sizeTo();
  }
  function hide() {
    if (!shown || !island) return;
    shown = false; big = false; island.classList.remove("isl-big");
    island.classList.remove("isl-on"); island.classList.add("isl-out");
    document.documentElement.classList.remove("island-on", "island-tall", "island-face");
    document.documentElement.style.removeProperty("--isl-bottom");
    hideTimer = setTimeout(function () { if (!shown && island) island.classList.remove("isl-out"); }, 600);
  }
  function expand(on) {
    if (!island || mode !== "media" || (on && !current)) return;
    big = on;
    island.classList.toggle("isl-big", on);
    island.querySelector(".isl-expanded").setAttribute("aria-hidden", on ? "false" : "true");
    island.querySelector(".isl-compact").setAttribute("aria-hidden", on ? "true" : "false");
    sizeTo(); paint();
    if (!on && current && !audible(current)) hide();
  }
  function label(m) {
    var w = what(m);
    island.querySelector(".isl-title").textContent = w[0];
    island.querySelector(".isl-glyph").innerHTML = GLYPH[w[1]];
    island.querySelector(".isl-art").innerHTML = GLYPH[w[1]];
    island.querySelector(".isl-t1").textContent = w[0];
    island.querySelector(".isl-t2").textContent = w[2];
    island.setAttribute("data-kind", w[1]);
  }
  // The time bar as a scrubber, as on an iPhone: hold it and it swells; the recording follows your finger (sought a few
  // times a second while you drag, exactly where you let go); the times beside it count with you. The live feed has
  // no end to scrub to, so its bar stays a plain LIVE bar.
  var scrubbing = false, scrubAt = 0, scrubFrac = 0, sought = 0;
  function scrubber(row, track) {
    function frac(e) {
      var r = track.getBoundingClientRect();
      return r.width ? Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) : 0;
    }
    function scrubbable() { return big && current && isFinite(current.duration) && current.duration > 0 && !island.classList.contains("isl-is-live"); }
    function preview(f) {
      var d = current.duration;
      island.querySelector(".isl-fill").style.width = (100 * f).toFixed(2) + "%";
      island.querySelector(".isl-cur").textContent = clock(f * d);
      island.querySelector(".isl-dur").textContent = "-" + clock(d - f * d);
    }
    function seek(f, now, holding) {
      sought = now;
      var d = current.duration, t = f * d;
      if (holding) t = Math.min(t, Math.max(0, d - 0.15));         // (held at the very end it must not "end" and fold up)
      try { current.currentTime = t; } catch (e) {}
    }
    row.addEventListener("pointerdown", function (e) {
      if (e.button || !scrubbable()) return;
      e.preventDefault(); e.stopPropagation();
      scrubbing = true; scrubAt = e.pointerId;
      try { row.setPointerCapture(e.pointerId); } catch (x) {}
      island.classList.add("isl-scrub");
      scrubFrac = frac(e); preview(scrubFrac); seek(scrubFrac, performance.now(), true);
    });
    row.addEventListener("pointermove", function (e) {
      if (!scrubbing || e.pointerId !== scrubAt || !current) return;
      scrubFrac = frac(e); preview(scrubFrac);
      var now = performance.now();
      if (now - sought > 90) seek(scrubFrac, now, true);          // (the video shows the place as you drag)
    });
    function end(e) {
      if (!scrubbing || (e.pointerId !== undefined && e.pointerId !== scrubAt)) return;
      scrubbing = false;
      island.classList.remove("isl-scrub");
      if (current && isFinite(current.duration)) seek(scrubFrac, performance.now());
      setTimeout(paint, 60);
    }
    row.addEventListener("pointerup", end);
    row.addEventListener("pointercancel", end);
    row.addEventListener("lostpointercapture", end);
  }
  function clock(s) { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + ("0" + s % 60).slice(-2); }
  function paint() {                                                // the expanded view's time and buttons
    if (!island || !current || !big) return;
    var live = island.getAttribute("data-kind") === "live" || !isFinite(current.duration);
    island.classList.toggle("isl-is-live", live);
    if (!scrubbing) {                                               // (while dragging, the bar follows the finger)
      island.querySelector(".isl-cur").textContent = live ? "" : clock(current.currentTime);
      island.querySelector(".isl-dur").textContent = live ? "LIVE" : "-" + clock(current.duration - current.currentTime);
      island.querySelector(".isl-fill").style.width = live ? "100%" : (100 * current.currentTime / (current.duration || 1)).toFixed(2) + "%";
    }
    var p = island.querySelector(".isl-play");
    p.innerHTML = current.paused ? ICON.play : ICON.pause; p.setAttribute("aria-label", current.paused ? "Play" : "Pause");
  }
  function act(a) {
    var m = current; if (!m) return;
    if (a === "play") { if (m.paused) { var p = m.play(); if (p && p.catch) p.catch(function () {}); } else m.pause(); }
    setTimeout(paint, 30);
  }

  // ---------- each frame: the spectrum ----------
  function feed(set, bands, g, dt, now, n) {
    var fall = Math.exp(-dt / 140);                                 // up at once, down over a moment (as Apple's)
    for (var i = 0; i < n; i++) {
      var v;
      if (g) {
        var b = bands[i], peak = 0, sum = 0;
        for (var k = b[0]; k < b[1]; k++) { var x = g.freq[k]; if (x > peak) peak = x; sum += x; }
        v = (0.7 * peak + 0.3 * sum / (b[1] - b[0])) / 255;
        v = Math.pow(v, 1.7) * (0.9 + 0.45 * i / n);               // (the highs are quieter: lift them a little)
      } else v = 0.25 + 0.2 * Math.sin(now / 260 + i * 0.9) * Math.sin(now / 410 + i * 0.37);
      set.level[i] = v > set.level[i] ? v : set.level[i] * fall + v * (1 - fall);
      set.bars[i].style.setProperty("--h", Math.min(1, set.level[i]).toFixed(3));
    }
  }
  function frame(now) {
    raf = 0;
    var dt = last ? Math.min(100, now - last) : 16; last = now;
    if (!current || !current.isConnected) {
      if (current && now < graceUntil && shown) { flat(small); raf = requestAnimationFrame(frame); return; }
      current = null; settle(); return;
    }
    var g = graphs && graphs.get(current), loud = 0;
    if (audible(current)) {
      if (g) {
        g.an.getByteFrequencyData(g.freq); g.an.getByteTimeDomainData(g.wave);
        for (var j = 0; j < g.wave.length; j += 8) { var d = (g.wave[j] - 128) / 128; loud += d * d; }
        loud = Math.sqrt(loud / (g.wave.length / 8));
      } else loud = 0.05;
      if (loud > 0.012) { quietSince = 0; if (mode === "media") { build(); if (labelled !== current) { label(current); labelled = current; } show(); } }
      else if (!quietSince) quietSince = now;
      else if (now - quietSince > 1400 && !big) hide();             // silent a moment: fold up (not while opened)
    } else if (!big) {
      if (now < graceUntil && shown) { flat(small); raf = requestAnimationFrame(frame); return; }   // (paused a moment)
      settle(); return;
    }
    if (shown && mode === "media") {
      if (big) { if (audible(current)) feed(large, g && g.large, g, dt, now, BIG); else flat(large); }
      else feed(small, g && g.small, g, dt, now, SMALL);
    }
    raf = requestAnimationFrame(frame);
  }
  function flat(set) { for (var i = 0; i < set.bars.length; i++) { set.level[i] *= 0.8; set.bars[i].style.setProperty("--h", set.level[i].toFixed(3)); } }
  function settle() {
    if (!big) { hide(); flat(small); }
    last = 0;
  }
  function watch(m) {
    if (!audible(m)) { if (m === current && !big) { settle(); } else if (m === current) paint(); return; }
    graph(m);
    if (ctx && ctx.state === "suspended") ctx.resume().catch(function () {});
    current = m; quietSince = 0; graceUntil = 0;
    if (!raf) raf = requestAnimationFrame(frame);
  }
  ["play", "playing", "pause", "ended", "volumechange", "emptied", "timeupdate"].forEach(function (type) {
    document.addEventListener(type, function (e) {
      var m = e.target;
      if (!m || (m.tagName !== "VIDEO" && m.tagName !== "AUDIO")) return;
      if (type === "timeupdate") { if (m === current) paint(); return; }
      if (type === "ended" || type === "emptied") { if (m === current) { big = false; if (island) island.classList.remove("isl-big"); current = null; settle(); } return; }
      if (type === "pause") {
        if (m === current) { if (big) paint(); else { graceUntil = performance.now() + GRACE; if (!raf) raf = requestAnimationFrame(frame); } }
        return;
      }
      watch(m);
      if (big) paint();
    }, true);                                                        // (media events do not bubble)
  });
  window.addEventListener("resize", function () { if (shown) sizeTo(); });

  // ---------- a second bubble, as an iPhone's island splits when two things go on at once ----------
  // A new violation comes in while the island is up: a bubble with the warning sign drips off the island's right end
  // on a neck of the same black that thins and breaks (liquid.js), waits a few seconds, then runs back and melts into
  // the island. (The notification drops in under the island as well: the bubble only says something came.)
  var WARN = '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true"><path d="M12 4 3.4 19.2h17.2z" fill="#ff453a" ' +
             'stroke="#ff453a" stroke-width="2.4" stroke-linejoin="round"/><path d="M12 9.6v4.4" stroke="#fff" stroke-width="2.2" ' +
             'stroke-linecap="round"/><circle cx="12" cy="16.7" r="1.25" fill="#fff"/></svg>';
  var drop = null, dropRaf = 0, dropT0 = 0, OUT = 650, HOLD = 4200, BACK = 560, GAP = 10, REACH = 9;
  function dropBuild() {
    drop = document.createElement("div");
    drop.className = "isl-drop";
    drop.setAttribute("aria-hidden", "true");
    drop.innerHTML = '<svg class="isl-drop-ink"><path/></svg><span class="isl-drop-face">' + WARN + '</span>';
    document.body.appendChild(drop);
  }
  function backOut(t) { var c = 1.6; t -= 1; return 1 + (c + 1) * t * t * t + c * t * t; }     // (a small overshoot)
  function splitOff() {
    if (!shown || big || mode !== "media" || calm || !island) return;
    if (!drop) dropBuild();
    var now = performance.now();
    // already out: it stays a little longer; on its way back in: it comes out again from where it is
    if (dropRaf && now - dropT0 < OUT + HOLD) { dropT0 = Math.max(dropT0, now - OUT); return; }
    dropT0 = now;
    drop.classList.add("on");
    if (!dropRaf) dropRaf = requestAnimationFrame(dropFrame);
  }
  function dropFrame(now) {
    dropRaf = 0;
    var t = now - dropT0, out;
    if (!shown || big || mode !== "media") t = Math.max(t, OUT + HOLD + BACK);       // (the island went away: done)
    if (t < OUT) out = backOut(t / OUT);
    else if (t < OUT + HOLD) out = 1;
    else if (t < OUT + HOLD + BACK) { var u = (t - OUT - HOLD) / BACK; out = 1 - u * u * (3 - 2 * u); }
    else { drop.classList.remove("on"); drop.querySelector("path").setAttribute("d", ""); return; }
    var r = island.getBoundingClientRect(), R = r.height / 2, cy = r.top + R;
    var rad = R * (0.55 + 0.45 * Math.min(1, out));
    var cx = (r.right - R) + out * (R + GAP + R);           // from inside the island's right end to beside it
    var c = { left: cx - rad, top: cy - rad, right: cx + rad, bottom: cy + rad };
    var gap = c.left - r.right, k = Math.max(0, Math.min(1, 1 - gap / REACH));
    var x0 = Math.floor(r.left) - 4, y0 = Math.floor(r.top) - 4;
    var box = { left: r.left - x0, top: r.top - y0, right: r.right - x0, bottom: r.bottom - y0 };
    var cc = { left: c.left - x0, top: c.top - y0, right: c.right - x0, bottom: c.bottom - y0 };
    var d = "M" + (cc.left) + "," + (cy - y0) + " a" + rad + "," + rad + " 0 1,0 " + (2 * rad) + ",0 a" + rad + "," + rad + " 0 1,0 " + (-2 * rad) + ",0 Z";
    if (window.RSLiquid && gap > 0) d += " " + window.RSLiquid.neck(box, cc, k);
    var svg = drop.firstChild;
    svg.style.left = x0 + "px"; svg.style.top = y0 + "px";
    svg.setAttribute("width", Math.ceil(c.right - x0 + 24)); svg.setAttribute("height", Math.ceil(r.bottom - y0 + 4));
    svg.firstChild.setAttribute("d", d);
    var face = drop.lastChild, seen = Math.max(0, Math.min(1, (gap - 2) / 6));
    face.style.left = (cx - 9) + "px"; face.style.top = (cy - 9) + "px";
    face.style.opacity = seen.toFixed(2); face.style.transform = "scale(" + (0.6 + 0.4 * seen).toFixed(3) + ")";
    dropRaf = requestAnimationFrame(dropFrame);
  }
  document.addEventListener("rs-new-violation", function () { splitOff(); });

  // ---------- for the rest of the app: Face ID while signing in (face.js) ----------
  window.RSIsland = {
    split: splitOff,                                                 // (the second bubble, above)
    face: function (state, text) {                                   // "scan", "ok", "fail", or null to finish
      build();
      if (!state) { mode = "media"; island.classList.remove("isl-faceid"); island.removeAttribute("data-face"); hide(); return; }
      mode = "face"; big = false; island.classList.remove("isl-big");
      island.classList.add("isl-faceid"); island.setAttribute("data-face", state);
      var f = island.querySelector(".isl-face");
      if (!f.firstChild) f.innerHTML = window.RSFaceGlyph ? window.RSFaceGlyph() : "";
      f.setAttribute("aria-label", text || "");
      show();
    }
  };
})();
