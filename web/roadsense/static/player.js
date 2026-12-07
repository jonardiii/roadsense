/* Glass media controls for the video clip, the microphone sound and the live feed.
   The browser's own controls are replaced by a glass bar: play, a scrubber, the time, volume and, for video,
   full screen. If this script does not run, the native controls stay (the elements keep their `controls`).
   A <video data-live> is a live feed, like CCTV or YouTube Live: the scrubber covers the minutes that can be
   rewound, the time shows the clock time of the moment on screen, and a LIVE button jumps back to now. The page
   that runs the feed may give the video two functions: rsLiveEdge() (where "now" is) and rsClock() (the Date of
   the moment on screen). */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var PATHS = {
    play: '<path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z" fill="currentColor"/>',
    pause: '<rect x="6.5" y="5" width="3.8" height="14" rx="1.4" fill="currentColor"/><rect x="13.7" y="5" width="3.8" height="14" rx="1.4" fill="currentColor"/>',
    vol: '<path d="M4 9.5v5h3.4l4.6 3.8V5.7L7.4 9.5z" fill="currentColor"/><path d="M15.4 9a4.2 4.2 0 0 1 0 6M17.6 6.6a7.6 7.6 0 0 1 0 10.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    low: '<path d="M4 9.5v5h3.4l4.6 3.8V5.7L7.4 9.5z" fill="currentColor"/><path d="M15.4 9a4.2 4.2 0 0 1 0 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    mute: '<path d="M4 9.5v5h3.4l4.6 3.8V5.7L7.4 9.5z" fill="currentColor"/><path d="M15.5 9.5l5 5M20.5 9.5l-5 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    full: '<path d="M4.5 9.5V5.5a1 1 0 0 1 1-1h4M14.5 4.5h4a1 1 0 0 1 1 1v4M19.5 14.5v4a1 1 0 0 1-1 1h-4M9.5 19.5h-4a1 1 0 0 1-1-1v-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>',
    exit: '<path d="M9.5 4.5v4a1 1 0 0 1-1 1h-4M19.5 9.5h-4a1 1 0 0 1-1-1v-4M14.5 19.5v-4a1 1 0 0 1 1-1h4M4.5 14.5h4a1 1 0 0 1 1 1v4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
  };

  function icon(name) {
    var s = document.createElementNS(NS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "20"); s.setAttribute("height", "20");
    s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
    s.innerHTML = PATHS[name];
    return s;
  }
  function el(tag, cls, attrs) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    for (var k in (attrs || {})) n.setAttribute(k, attrs[k]);
    return n;
  }
  function setIcon(btn, name) { btn.textContent = ""; btn.appendChild(icon(name)); }
  /* The volume button is one speaker, as Apple's: its three sound waves come and go with the level (one, two or three,
     each easing in or out), and muted they all fold away while a slash is drawn across it (style.css .gspk). */
  var spkN = 0;
  function speaker(btn) {
    var s = document.createElementNS(NS, "svg"), id = "gspk-cut-" + (++spkN);
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", "20"); s.setAttribute("height", "20");
    s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false"); s.setAttribute("class", "gspk");
    // muted, the speaker moves in to the middle and the slash cuts a clean gap through it (the "cut" in its mask)
    s.innerHTML = '<mask id="' + id + '" maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24"><rect width="24" height="24" fill="#fff"/>' +
      '<path class="cut" d="M2.2 4.8l13.6 14.4" stroke="#000" stroke-width="4.6" stroke-linecap="round" fill="none" pathLength="1"/></mask>' +
      '<path class="body" mask="url(#' + id + ')" d="M3.2 9.6v4.8h3.2l4.6 3.9V5.7L6.4 9.6z" fill="currentColor"/>' +
      '<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">' +
      '<path class="w w1" d="M13.9 10.1a2.7 2.7 0 0 1 0 3.8"/><path class="w w2" d="M16.2 7.9a5.8 5.8 0 0 1 0 8.2"/>' +
      '<path class="w w3" d="M18.6 5.6a9.1 9.1 0 0 1 0 12.8"/><path class="slash" d="M5.2 4.8l13.6 14.4" pathLength="1"/></g>';
    btn.textContent = ""; btn.appendChild(s);
    return s;
  }
  function speakerLevel(s, v) { s.setAttribute("data-level", v <= 0 ? 0 : v <= 0.34 ? 1 : v <= 0.67 ? 2 : 3); }
  function fmt(s) {
    if (!isFinite(s) || s < 0) s = 0;
    s = Math.floor(s);
    return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }

  /* ---- the knob: solid white at rest, Liquid Glass while it is held (what Apple does for sliders) ---- */
  var chromium = !!(window.chrome || (navigator.userAgentData && navigator.userAgentData.brands &&
                    navigator.userAgentData.brands.some(function (b) { return /Chromium/i.test(b.brand); })));
  var KNOB_W = 46, KNOB_H = 30, knobReady = false;
  function setupKnobLens() {            /* an SVG displacement map shaped like the rim of a glass capsule: it bends what is under the knob */
    if (knobReady || !chromium) return;
    knobReady = true;
    try {
      var c = document.createElement("canvas"); c.width = KNOB_W; c.height = KNOB_H;
      var g = c.getContext("2d"), img = g.createImageData(KNOB_W, KNOB_H), d = img.data;
      var r = Math.min(KNOB_W, KNOB_H) / 2, rim = 8, i = 0;
      for (var y = 0; y < KNOB_H; y++) {
        for (var x = 0; x < KNOB_W; x++, i += 4) {
          var px = x + .5, py = y + .5;
          var cx = Math.min(Math.max(px, r), KNOB_W - r), cy = Math.min(Math.max(py, r), KNOB_H - r);
          var vx = px - cx, vy = py - cy, dist = Math.sqrt(vx * vx + vy * vy);
          var inside = r - dist, t = inside >= rim ? 0 : inside <= 0 ? 1 : 1 - inside / rim;
          var m = t * t * (dist ? 1 / dist : 0);
          d[i] = 128 - vx * m * 127; d[i + 1] = 128 - vy * m * 127; d[i + 2] = 128; d[i + 3] = 255;
        }
      }
      g.putImageData(img, 0, 0);
      var svg = document.createElementNS(NS, "svg");
      svg.setAttribute("aria-hidden", "true"); svg.setAttribute("width", "0"); svg.setAttribute("height", "0"); svg.style.position = "absolute";
      svg.innerHTML = '<filter id="rs-knob" x="0" y="0" width="100%" height="100%" primitiveUnits="userSpaceOnUse" color-interpolation-filters="sRGB">' +
        '<feImage x="0" y="0" width="' + KNOB_W + '" height="' + KNOB_H + '" preserveAspectRatio="none" result="map" href="' + c.toDataURL() + '"/>' +
        '<feDisplacementMap in="SourceGraphic" in2="map" scale="16" xChannelSelector="R" yChannelSelector="G"/></filter>';
      document.body.appendChild(svg);
      document.documentElement.classList.add("knob-lens");
    } catch (e) { chromium = false; }
  }

  // A slider made of a groove and a knob. value runs from 0 to max; onInput(value) fires while it moves.
  function slider(label, max, value, onInput, onRelease) {
    var root = el("div", "gslider", { role: "slider", tabindex: "0", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": String(max) });
    var groove = el("div", "gtrack"); groove.appendChild(el("div", "gfillbar"));
    var knob = el("div", "gknob");
    root.appendChild(groove); root.appendChild(knob);
    var val = 0, held = false, text = null;
    function show(v) {
      val = Math.min(max, Math.max(0, v));
      root.style.setProperty("--v", (val / max).toFixed(4));
      root.setAttribute("aria-valuenow", String(Math.round(val)));
      if (text) root.setAttribute("aria-valuetext", text(val));
    }
    function fromPointer(e) {
      var r = root.getBoundingClientRect(), inset = 13, w = r.width - inset * 2;
      return w > 0 ? Math.min(1, Math.max(0, (e.clientX - r.left - inset) / w)) * max : 0;
    }
    root.addEventListener("pointerdown", function (e) {
      if (e.button) return;
      setupKnobLens();
      held = true; root.classList.add("held");
      try { root.setPointerCapture(e.pointerId); } catch (err) {}
      show(fromPointer(e)); onInput(val); e.preventDefault();
      root.setAttribute("data-pointer", "1");                     // pressed, not tabbed to: no focus ring
      try { root.focus({ preventScroll: true, focusVisible: false }); } catch (err) { root.focus({ preventScroll: true }); }
    });
    root.addEventListener("pointermove", function (e) { if (held) { show(fromPointer(e)); onInput(val); } });
    function release() { var was = held; held = false; root.classList.remove("held"); if (was && onRelease) onRelease(val); }
    root.addEventListener("blur", function () { root.removeAttribute("data-pointer"); });
    root.addEventListener("pointerup", release);
    root.addEventListener("pointercancel", release);
    root.addEventListener("lostpointercapture", release);
    root.addEventListener("keydown", function (e) {
      root.removeAttribute("data-pointer");                      // the keyboard is in use: show where focus is
      var big = max / 10, step = max / 100, v = val, k = e.key;
      if (k === "ArrowRight" || k === "ArrowUp") v += step;
      else if (k === "ArrowLeft" || k === "ArrowDown") v -= step;
      else if (k === "PageUp") v += big; else if (k === "PageDown") v -= big;
      else if (k === "Home") v = 0; else if (k === "End") v = max; else return;
      e.preventDefault(); e.stopPropagation(); show(v); onInput(val);
    });
    show(value);
    return { el: root, set: function (v) { if (!held) show(v); }, get: function () { return val; }, held: function () { return held; },
             describe: function (f) { text = f; show(val); } };
  }

  // The glass bar for one <video> or <audio>. `host` is the element that goes full screen (video only).
  /* A black sheet over the window while the browser goes into or out of full screen. The browser first resizes the
     whole page to the screen and only then hands the screen to the video (and on the way out the other way round),
     so for a moment the website itself showed at full-screen size behind it. The sheet hides that moment. Where
     the video is in view, the sheet has a hole for it, so only the page goes dark around it, as in QuickTime. */
  var fsShade = (function () {
    var s = null, raf = 0;
    function make() {
      if (!s) { s = document.createElement("div"); s.className = "fs-shade"; s.setAttribute("aria-hidden", "true"); document.body.appendChild(s); }
      return s;
    }
    function cut(r) {                     // the hole, in window pixels (none: all black)
      if (!r || !r.width) { s.style.clipPath = ""; return; }
      s.style.clipPath = "path(evenodd, 'M-10 -10H99999V99999H-10Z M" + r.left.toFixed(1) + " " + r.top.toFixed(1) + "h" + r.width.toFixed(1) +
                         "v" + r.height.toFixed(1) + "h" + (-r.width).toFixed(1) + "Z')";
    }
    function closeHole() { if (s) cut(null); }   // the page changes size: the hole would show it
    return {
      on: function (around) {
        make(); cancelAnimationFrame(raf);
        s.style.opacity = "1"; s.classList.add("on");
        cut(around ? around.getBoundingClientRect() : null);
        if (around) window.addEventListener("resize", closeHole, { once: true });
      },
      off: function (follow, ms) {        // fades away over ms, keeping a hole where `follow` is as it moves
        if (!s || !s.classList.contains("on")) return;
        window.removeEventListener("resize", closeHole);
        cancelAnimationFrame(raf);
        var t0 = 0;
        var step = function (now) {
          if (!t0) t0 = now;
          var k = ms ? Math.min(1, (now - t0) / ms) : 1;
          s.style.opacity = String(1 - k * k * (3 - 2 * k));
          cut(follow ? follow.getBoundingClientRect() : null);
          if (k < 1) raf = requestAnimationFrame(step);
          else { raf = 0; s.classList.remove("on"); s.style.clipPath = ""; }
        };
        if (ms) raf = requestAnimationFrame(step); else step(1);
      }
    };
  })();

  function makeBar(media, host) {
    var isVideo = media.tagName === "VIDEO";
    var live = media.hasAttribute("data-live");
    var bar = el("div", "gbar", { role: "group", "aria-label": isVideo ? "Video controls" : "Sound controls" });
    var play = el("button", "gbtn gplay", { type: "button", "aria-label": "Play" });
    var cur = el("span", "gtime", { "aria-hidden": "true" });
    /* the range the scrubber covers: the whole clip, or for a live feed the minutes that can be rewound */
    function range() {
      if (!live) return [0, duration()];
      var sk = media.seekable;
      if (!sk || !sk.length) return [0, 0];
      var a = sk.start(0), b = sk.end(sk.length - 1);
      var edge = media.rsLiveEdge ? media.rsLiveEdge() : null;
      if (edge && isFinite(edge) && edge > a) b = Math.min(b, edge);
      return [a, b];
    }
    function atLive() { var r = range(); return r[1] > 0 && r[1] - media.currentTime < 4; }
    function goLive() {
      var r = range();
      if (r[1] > 0) media.currentTime = r[1];
      if (media.paused) { var p = media.play(); if (p && p.catch) p.catch(function () {}); }
    }
    /* A clip on this computer follows the finger frame by frame. The live feed is fetched from the detector in
       2-second pieces, so dragging there only moves the clock (the moment you would land on); the video jumps once,
       when you let go, instead of fetching a piece at every position passed (which made it blink and spin). */
    function seekTo(v) {
      var r = range(), d = r[1] - r[0];
      if (d <= 0) return;
      if (live && v >= 995) { goLive(); return; }              /* dragged all the way right: back to live */
      media.currentTime = r[0] + v / 1000 * d; cur.textContent = label();
    }
    var seekS = slider(live ? "Rewind" : "Seek", 1000, 0, function (v) {
      if (!live || !seekS || !seekS.held()) { seekTo(v); return; }
      var r = range(), d = r[1] - r[0];
      if (d > 0) cur.textContent = v >= 995 ? "Live" : label(r[0] + v / 1000 * d);   // preview while dragging
    }, function (v) { if (live) seekTo(v); });
    var seek = seekS.el; seek.classList.add("gseek");
    var dur = el("span", "gtime", { "aria-hidden": "true" });
    var vol = el("div", "gvol");
    var mute = el("button", "gbtn", { type: "button", "aria-label": "Mute" });
    var levelS = slider("Volume", 100, 100, function (v) { media.muted = false; media.volume = v / 100; });
    var level = levelS.el; level.classList.add("gvolume");
    vol.appendChild(mute); vol.appendChild(level);
    setIcon(play, "play"); var spk = speaker(mute); speakerLevel(spk, 1);
    cur.textContent = live ? "Live" : "0:00"; dur.textContent = "0:00";
    /* Apple-style: separate pieces of clear glass instead of one bar: a round play button, a capsule with the
       times and the scrubber, a capsule for the volume, and a round full-screen button */
    var timeSeg = el("div", "gseg gseg-time");
    var liveBtn = null;
    if (live) {
      /* LIVE: a red dot while on the live edge; when behind, it takes you back */
      liveBtn = el("button", "glive", { type: "button", "aria-label": "Go to live" });
      liveBtn.innerHTML = '<span class="glive-dot" aria-hidden="true"></span>LIVE';
      liveBtn.addEventListener("click", goLive);
      timeSeg.appendChild(cur); timeSeg.appendChild(seek); timeSeg.appendChild(liveBtn);
      cur.classList.add("gclock");
    } else {
      timeSeg.appendChild(cur); timeSeg.appendChild(seek); timeSeg.appendChild(dur);
    }
    vol.classList.add("gseg");
    bar.appendChild(play); bar.appendChild(timeSeg); bar.appendChild(vol);
    var full = null;
    if (isVideo && host && (host.requestFullscreen || host.webkitRequestFullscreen)) {
      full = el("button", "gbtn", { type: "button", "aria-label": "Full screen" });
      setIcon(full, "full"); bar.appendChild(full);
    }

    var raf = 0;
    function duration() { return isFinite(media.duration) && media.duration > 0 ? media.duration : 0; }
    function label(at) {
      if (!live) return fmt(media.currentTime);
      var t = at === undefined ? media.currentTime : at;
      var when = media.rsClock ? media.rsClock() : null;            // the clock time of what is on screen now
      if (when && !isNaN(when.getTime())) {
        when = new Date(when.getTime() + (t - media.currentTime) * 1000);
        return when.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
      }
      var r = range();
      return at === undefined && atLive() ? "Live" : "\u2212" + fmt(r[1] - t);
    }
    function sync() {
      if (live) {
        var r = range(), d = r[1] - r[0];
        seekS.set(d > 0 ? (media.currentTime - r[0]) / d * 1000 : 1000);
        if (!seekS.held()) cur.textContent = label();             // while dragging, the preview time stays
        var on = atLive() && !media.paused;
        liveBtn.classList.toggle("on", on);
        liveBtn.setAttribute("aria-label", on ? "Watching live" : "Go to live");
        liveBtn.title = on ? "Watching live" : "Go to live";
        return;
      }
      var dd = duration();
      seekS.set(dd ? media.currentTime / dd * 1000 : 0);
      cur.textContent = fmt(media.currentTime); dur.textContent = fmt(dd);
    }
    seekS.describe(function () {
      if (!live) return fmt(media.currentTime) + " of " + fmt(duration());
      var r = range();
      return atLive() ? "Live" : fmt(r[1] - media.currentTime) + " behind live";
    });
    /* a live feed keeps growing while it is paused, so the scrubber is redrawn even then */
    if (live) setInterval(function () { if (media.paused) sync(); }, 1000);
    function loop() { sync(); raf = media.paused ? 0 : requestAnimationFrame(loop); }
    function toggle() { if (media.paused || media.ended) { var p = media.play(); if (p && p.catch) p.catch(function () {}); } else media.pause(); }
    function state() {
      var playing = !media.paused && !media.ended;
      setIcon(play, playing ? "pause" : "play"); play.setAttribute("aria-label", playing ? "Pause" : "Play");
      bar.setAttribute("data-playing", playing ? "1" : "0");
      if (host) host.setAttribute("data-playing", playing ? "1" : "0");
      if (playing && !raf) raf = requestAnimationFrame(loop); else sync();
    }
    function volume() {
      var v = media.muted ? 0 : media.volume;
      levelS.set(Math.round(v * 100));
      speakerLevel(spk, v);
      mute.setAttribute("aria-label", v === 0 ? "Unmute" : "Mute");
    }

    play.addEventListener("click", toggle);
    mute.addEventListener("click", function () {
      if (media.muted || media.volume === 0) { media.muted = false; if (media.volume === 0) media.volume = 0.6; } else media.muted = true;
    });
    if (full) {
      /* Entering and leaving full screen as Apple's player does: the video grows out of its place on the page to
         fill the screen, and shrinks back into it. The browser switches at once; the picture is then moved from
         where it was (worked out on the screen, since the window itself changes) to where it is now. */
      var was = null, fullAt = null;               // (fullAt: where it filled the screen, for leaving with Esc)
      var onScreen = function (r) {                 // a rectangle in the page, in screen pixels
        var bx = Math.max(0, (window.outerWidth - window.innerWidth) / 2);
        var by = Math.max(0, window.outerHeight - window.innerHeight - bx);
        return { left: r.left + window.screenX + bx, top: r.top + window.screenY + by, width: r.width, height: r.height };
      };
      var morph = function () {
        if (!was || calmMotion() || !host.animate) { was = null; host.classList.remove("morphing"); return; }
        var r = host.getBoundingClientRect(), now = onScreen({ left: r.left, top: r.top, width: r.width, height: r.height });
        if (!r.width || !was.width) { was = null; host.classList.remove("morphing"); return; }
        var a = { left: was.left - now.left + r.left, top: was.top - now.top + r.top, width: was.width, height: was.height };
        var kx = a.width / r.width, ky = a.height / r.height, from = was.radius, to = parseFloat(getComputedStyle(host).borderTopLeftRadius) || 0;
        was = null;
        host.style.zIndex = "60";                   // above the page while it shrinks back over it
        // (with translate and scale, not transform: the browser holds a full-screen element at transform: none
        // !important, which is why it grew in without any movement before; it leaves these two alone)
        var anim = host.animate([
          { translate: (a.left + a.width / 2 - r.left - r.width / 2) + "px " + (a.top + a.height / 2 - r.top - r.height / 2) + "px",
            scale: kx + " " + ky, borderRadius: from / Math.min(kx, ky) + "px", opacity: 1 },
          { translate: "0px 0px", scale: "1 1", borderRadius: to + "px", opacity: 1 }], { duration: 520, easing: zoomEase() });
        var done = function () { host.style.zIndex = ""; host.style.opacity = ""; host.classList.remove("morphing"); };
        anim.onfinish = done; anim.oncancel = done;
      };
      full.addEventListener("click", function () {
        var fs = document.fullscreenElement || document.webkitFullscreenElement;
        var r = host.getBoundingClientRect();
        was = onScreen({ left: r.left, top: r.top, width: r.width, height: r.height });
        was.radius = parseFloat(getComputedStyle(host).borderTopLeftRadius) || 0;
        host.classList.add("morphing");
        if (!fs) fsShade.on(host);                  // the page goes dark around the video before the browser resizes it
        var p = fs ? (document.exitFullscreen || document.webkitExitFullscreen).call(document)
                   : (host.requestFullscreen || host.webkitRequestFullscreen).call(host);
        if (p && p.catch) p.catch(function () { was = null; host.classList.remove("morphing"); fsShade.off(); });
      });
      var inFs = false;
      document.addEventListener("fullscreenchange", function () {
        var on = document.fullscreenElement === host;
        if (!on && !inFs) { if (!was) host.classList.remove("morphing"); return; }   // another video's change
        inFs = on;
        setIcon(full, on ? "exit" : "full"); full.setAttribute("aria-label", on ? "Exit full screen" : "Full screen");
        if (!on) fsShade.on(null);                  // until the window has shrunk back, the page would show at full size
        if (!was && !on && fullAt) {                // left with Esc or the browser's own way: shrink back all the same
          was = fullAt; was.radius = 0; host.classList.add("morphing");
        }
        if (on) { fullAt = null; setTimeout(function () {
          var q = host.getBoundingClientRect(); fullAt = onScreen({ left: q.left, top: q.top, width: q.width, height: q.height }); }, 300); }
        else fullAt = null;
        var moving = !!was;
        if (!moving) host.classList.remove("morphing");
        else host.style.opacity = "0";              // hold the picture back until the window has its new size
        // the window takes a moment to change size: wait for it, then move the picture and lift the black sheet
        // (going in, the video and its black backdrop already cover everything; coming out, the page fades in
        // around the video while it shrinks back into its place)
        var t = 0, go = function () {
          window.removeEventListener("resize", go); clearTimeout(t);
          requestAnimationFrame(function () {
            host.style.opacity = "";
            var anim = moving && !calmMotion();
            morph();
            if (on) fsShade.off(); else fsShade.off(host, anim ? 520 : 160);
          });
        };
        var full2 = window.innerWidth >= screen.width - 1 && window.innerHeight >= screen.height - 1;
        if (on ? full2 : !full2) { go(); return; }   // the window already has its new size
        t = setTimeout(go, 160);
        window.addEventListener("resize", go);
      });
    }
    ["play", "pause", "ended", "emptied"].forEach(function (n) { media.addEventListener(n, state); });
    ["loadedmetadata", "durationchange", "timeupdate", "seeked"].forEach(function (n) { media.addEventListener(n, sync); });
    media.addEventListener("volumechange", volume);
    state(); volume(); sync();

    if (isVideo) {
      var pieces = [play, timeSeg, vol].concat(full ? [full] : []);
      /* Adaptive glass, done calmly, as Apple does: the whole bar (and the big play button) takes ONE tone from
         the picture under the bar: white icons over most pictures, dark icons only over a clearly bright one. It
         changes only for a clear difference, at most once every two seconds, and never while the scrubber is
         being dragged or the video is jumping to a new place, so a live feed or a scrub does not make it flicker. */
      var cv = document.createElement("canvas"), cx = null;
      cv.width = 64; cv.height = 36;
      try { cx = cv.getContext("2d", { willReadFrequently: true }); } catch (e) { cx = null; }
      var current = "dark", changedAt = 0, quietUntil = 0;
      var setTone = function (t) {
        var big = host ? host.querySelector(".gbig") : null;
        pieces.concat(big ? [big] : []).forEach(function (p) { if (p.getAttribute("data-tone") !== t) p.setAttribute("data-tone", t); });
      };
      setTone(current);
      var tone = function () {
        if (!cx || media.readyState < 2 || !media.videoWidth || seekS.held() || media.seeking) return;
        var now = performance.now();
        if (now < quietUntil) return;
        var vr = media.getBoundingClientRect(), br = bar.getBoundingClientRect();
        if (!vr.width || !vr.height) return;
        try { cx.drawImage(media, 0, 0, 64, 36); } catch (e) { return; }
        var y0 = Math.max(0, Math.floor((br.top - vr.top) / vr.height * 36)), y1 = Math.min(36, Math.ceil((br.bottom - vr.top) / vr.height * 36));
        var x0 = Math.max(0, Math.floor((br.left - vr.left) / vr.width * 64)), x1 = Math.min(64, Math.ceil((br.right - vr.left) / vr.width * 64));
        if (x1 <= x0 || y1 <= y0) return;
        var d;
        try { d = cx.getImageData(x0, y0, x1 - x0, y1 - y0).data; } catch (e) { cx = null; return; }
        var sum = 0, n = 0;
        for (var i = 0; i < d.length; i += 4) { sum += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2]; n++; }
        var L = sum / n / 255;
        var want = current === "light" ? (L < 0.6 ? "dark" : "light") : (L > 0.8 ? "light" : "dark");
        if (want !== current && now - changedAt > 2000) { current = want; changedAt = now; }
        setTone(current);                          // also reaches the big play button, made after the bar
      };
      setTimeout(function () { setTone(current); }, 0);
      var toneTimer = 0;
      var toneLoop = function () { tone(); toneTimer = media.paused ? 0 : setTimeout(toneLoop, 700); };
      ["loadeddata", "pause"].forEach(function (n) { media.addEventListener(n, tone); });
      media.addEventListener("seeking", function () { quietUntil = performance.now() + 900; });
      media.addEventListener("seeked", function () { setTimeout(tone, 950); });
      media.addEventListener("play", function () { clearTimeout(toneTimer); toneLoop(); });
      window.addEventListener("resize", tone);
    }
    bar.toggle = toggle;
    return bar;
  }

  function calmMotion() { return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches; }
  function zoomEase() { return getComputedStyle(document.documentElement).getPropertyValue("--spring-zoom").trim() || "cubic-bezier(.2, .85, .25, 1)"; }
  function seekStart(m) { return m.seekable && m.seekable.length ? m.seekable.start(0) : 0; }
  function seekEnd(m) { return m.seekable && m.seekable.length ? m.seekable.end(m.seekable.length - 1) : m.currentTime; }

  function enhance(media) {
    if (!media || media.getAttribute("data-glass")) return null;
    media.setAttribute("data-glass", "1");
    media.removeAttribute("controls"); media.controls = false;
    var isVideo = media.tagName === "VIDEO";
    var w = el("div", "gplayer " + (isVideo ? "video" : "audio"), { tabindex: "0" });
    media.parentNode.insertBefore(w, media);
    w.appendChild(media);
    var bar = makeBar(media, w);
    w.appendChild(bar);
    if (isVideo) {
      var big = el("button", "gbig", { type: "button", "aria-label": "Play video" });
      big.appendChild(icon("play"));
      big.addEventListener("click", bar.toggle);
      w.appendChild(big);
      media.addEventListener("click", bar.toggle);
      /* The controls stay while they are wanted: shown on any movement, kept while the pointer is on the bar or a
         slider is held or a keyboard user is on them, and faded only after 3 s of stillness (0.8 s after the
         pointer leaves the picture), so moving in and out of the video does not keep flashing them. */
      var idle = 0;
      var hide = function () {
        if (media.paused) return;
        var f = document.activeElement;
        var keyboard = f && w.contains(f) && f !== w && f.matches && f.matches(":focus-visible");
        var busy = bar.matches(":hover") || !!bar.querySelector(".gslider.held");
        if (keyboard || busy) { idle = setTimeout(hide, 1000); return; }
        w.classList.add("idle");
      };
      var wake = function () {
        clearTimeout(idle);
        if (w.classList.contains("idle")) w.classList.remove("idle");
        if (!media.paused) idle = setTimeout(hide, 3000);
      };
      ["pointermove", "pointerdown", "focusin", "play", "pause"].forEach(function (n) { (n === "play" || n === "pause" ? media : w).addEventListener(n, wake); });
      w.addEventListener("pointerleave", function () { clearTimeout(idle); if (!media.paused) idle = setTimeout(hide, 800); });
    }
    w.addEventListener("keydown", function (e) {
      if (e.target !== w) return;
      var k = e.key;
      if (k === " " || k === "k") { e.preventDefault(); bar.toggle(); }
      else if (k === "ArrowRight") media.currentTime = Math.min(isFinite(media.duration) ? media.duration : seekEnd(media), media.currentTime + 5);
      else if (k === "ArrowLeft") media.currentTime = Math.max(seekStart(media), media.currentTime - 5);
      else if (k === "m") media.muted = !media.muted;
    });
    return w;
  }

  window.RoadsensePlayer = { enhance: enhance, bar: makeBar };
  document.addEventListener("DOMContentLoaded", function () {
    var list = document.querySelectorAll("video[controls], audio[controls]");
    for (var i = 0; i < list.length; i++) enhance(list[i]);
  });
})();
