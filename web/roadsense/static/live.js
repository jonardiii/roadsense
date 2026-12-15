/* The Live feed page: plays the detector's live picture with the microphone's sound (HLS, through hls.js), which
   can be paused and rewound like CCTV, and keeps the camera and microphone status up to date.
   If the detector has no stream with sound (an older detector, or no ffmpeg), the picture alone is shown.

   What covers the player depends on the camera, because the loading indicator is about the picture:
     offline       neither the camera nor the microphone is online (or the detector is not running):
                   a still card, no spinner, no controls
     reconnecting  the camera dropped while the detector runs: the spinner over the picture, while the
                   microphone's sound (if it is online) keeps playing
     loading       the camera is online and the picture is on its way (connecting, or the video is buffering)
     playing       nothing covers it */
(function () {
  "use strict";
  var stage = document.getElementById("live-stage");
  var pill = document.getElementById("devstat");
  var pillText = document.getElementById("devstat-text");
  var details = document.getElementById("devstat-details");
  var statusUrl = (stage && stage.getAttribute("data-status")) || (pill && "/admin/live/status");

  var dev = {
    running: !stage || stage.getAttribute("data-running") === "1",
    camera: !!stage && stage.getAttribute("data-camera") === "1",
    mic: !!stage && stage.getAttribute("data-mic") === "1"
  };
  var streamOk = false, buffering = false;

  /* ---- what covers the player ---- */
  var loadText = document.getElementById("live-load-text");
  var offSub = document.getElementById("live-off-sub");
  function render() {
    if (!stage) return;
    var mode;
    if (!dev.running || (!dev.camera && !dev.mic)) mode = "offline";
    else if (!dev.camera) mode = "reconnecting";
    else if (!streamOk || buffering) mode = "loading";
    else mode = "playing";
    if (stage.getAttribute("data-mode") !== mode) stage.setAttribute("data-mode", mode);
    if (loadText) loadText.textContent = mode === "reconnecting" ? "Camera reconnecting…" : "Connecting…";
    if (offSub) offSub.textContent = dev.running ? "Reconnecting camera and microphone…" : "Starts when the detector is running.";
  }

  /* ---- camera and microphone status, every 5 s ---- */
  function poll() {
    if (!statusUrl || document.hidden) return;
    fetch(statusUrl, { credentials: "same-origin", cache: "no-store" }).then(function (r) {
      return r.ok ? r.json() : null;
    }).then(function (st) {
      if (!st) return;
      if (window.roadsenseStatus) window.roadsenseStatus(st);   // the Online/Offline pill at the top (status.js)
      if (pill) {
        pillText.textContent = st.sentence;
        pill.classList.remove("ok", "warn", "bad");
        pill.classList.add(st.level);
      }
      if (details) details.textContent = st.details || "";
      var wasOff = !dev.running || (!dev.camera && !dev.mic);
      dev = { running: !!st.running, camera: !!st.camera, mic: !!st.mic };
      render();
      // the detector came back: connect now instead of waiting for the next retry
      if (wasOff && dev.running && (dev.camera || dev.mic) && !streamOk) { failures = 0; clearTimeout(timer); start(); }
      watch();
    }).catch(function () {});
  }
  if (pill) { setInterval(poll, 5000); document.addEventListener("visibilitychange", poll); }

  // A last guard, checked with every status poll: the camera is online, yet no picture has come for 20 s since the
  // player started (or the picture has been stuck loading for 15 s), so start the player again, as a reload would.
  function watch() {
    if (!stage || !video || !dev.running || !(dev.camera || dev.mic) || document.hidden) return;
    if (video.ended && !timer) { start(); return; }
    if (video.paused && streamOk) return;
    var now = Date.now();
    if (!streamOk && !img && lastStart && now - lastStart > 20000) { start(); return; }
    // the picture stands still while it should play (no "waiting" from the browser, just no time passing): the
    // stream it had is over (an older detector served its last run's minutes while starting). Start again.
    if (streamOk && hls && !video.paused && !video.seeking) {
      if (video.currentTime !== lastTime) { lastTime = video.currentTime; movedAt = now; }
      else if (movedAt && now - movedAt > 9000) { movedAt = 0; start(); return; }
    } else { movedAt = now; lastTime = video.currentTime; }
    if (buffering) { if (!waitingSince) waitingSince = now; else if (now - waitingSince > 15000) { waitingSince = 0; start(); } }
    else waitingSince = 0;
  }

  if (!stage) return;
  var video = document.getElementById("live-video");

  /* ---- the frame takes the picture's shape ----
     The detector can send one camera (16:9), or both cameras stacked as FaceTime shows two people (live_layout
     "stack", taller than wide). A 16:9 frame would show the stack small between black bars, so the frame takes the
     picture's own shape, as wide as the page allows while the whole picture still fits in the window. The shape is
     remembered, so on the next visit the frame has it before the first picture comes (no jump). */
  var SHAPE_KEY = "roadsense-live-shape";
  /* ---- both cameras side by side: All in One, Side by Side or Plate (camview.js) ----
     The frame takes the shape of what is shown, at every step while the view moves, so the picture always fills it:
     one camera across it is as large as one camera's picture was before the cameras went side by side, while the
     title and the row under it still fit in the window. */
  var shapeNow = 0;
  var cam = window.RSCamView ? window.RSCamView.attach(video, document.getElementById("camview"), { onFrame: frame }) : null;
  function frame() {
    if (!shapeNow) return;
    var a = cam ? cam.aspect() : shapeNow, room = cam ? cam.reserve() : 300;
    if (!(a > 0) || !isFinite(a)) return;
    if (Math.abs(a - 16 / 9) < 0.02 && room >= 299.5) { stage.style.aspectRatio = ""; stage.style.width = ""; return; }
    stage.style.aspectRatio = a.toFixed(4);
    stage.style.width = "min(100%, calc(max(320px, 100svh - " + room.toFixed(1) + "px) * " + a.toFixed(4) + "))";
  }
  function shape(r) {
    if (!r || !isFinite(r) || r <= 0) return;
    shapeNow = r;
    // both cameras side by side (about 3.5 times as wide as tall): the page may use the screen's whole width for it,
    // past the width the other pages keep to (on a 1080p projector each camera is then 40% larger)
    document.documentElement.classList.toggle("live-wide", r > 2.2);
    try { localStorage.setItem(SHAPE_KEY, String(r)); } catch (e) {}
    if (cam) cam.setShape(r);           // sizes the frame for the chosen view (frame(), on each of its steps)
    else frame();
  }
  try { shape(parseFloat(localStorage.getItem(SHAPE_KEY))); } catch (e) {}
  function fromVideo() { if (video.videoWidth && video.videoHeight) shape(video.videoWidth / video.videoHeight); }
  video.addEventListener("loadedmetadata", fromVideo);
  video.addEventListener("resize", fromVideo);          // the detector switched layout while the page was open
  var hlsUrl = stage.getAttribute("data-hls"), mjpegUrl = stage.getAttribute("data-mjpeg");
  // Watched from outside this laptop (online through Tailscale Funnel, a phone...), the player takes the detector's
  // lighter copy, as YouTube sends a smaller stream over a slower line; this laptop keeps the camera's own picture.
  var away = !/^(localhost|127\.0\.0\.1|\[::1\])$/i.test(location.hostname);
  var onlineUrl = away ? stage.getAttribute("data-hls-online") : "";
  function source() { return onlineUrl || hlsUrl; }
  var hls = null, img = null, failures = 0, timer = 0;

  function play() {
    // with sound if the browser allows it; otherwise start muted (the volume button turns the sound on)
    video.muted = false;
    var p = video.play();
    if (p && p.catch) p.catch(function () { video.muted = true; var q = video.play(); if (q && q.catch) q.catch(function () {}); });
  }

  function pictureOnly() {
    /* the stream with sound is not there: show the picture alone (no sound, no rewind) and keep trying */
    if (img || !mjpegUrl) return;
    img = new Image();
    img.className = "live-img";
    img.alt = "Live feed (no sound)";
    img.onload = function () {
      streamOk = true; stage.classList.add("picture-only"); render();
      if (cam && img) cam.setSource(img);
      if (img && img.naturalWidth) shape(img.naturalWidth / img.naturalHeight);
    };
    img.onerror = function () { if (img) img.remove(); img = null; };
    img.src = mjpegUrl;
    stage.appendChild(img);
  }
  function dropPicture() {
    if (img) { img.onerror = null; img.src = ""; img.remove(); img = null; stage.classList.remove("picture-only"); }
    if (cam) cam.setSource(video);
  }

  function retry() {
    streamOk = false; render();
    failures++;
    clearTimeout(timer);
    // while nothing is online there is nothing to fetch: poll() starts it again when the detector is back
    if (!dev.running || (!dev.camera && !dev.mic)) return;
    if (failures >= 2) pictureOnly();
    timer = setTimeout(start, Math.min(15000, 3000 * failures));
  }

  // The detector says its camera and microphone are connected while it is still getting ready (loading its models),
  // before its live stream exists. The player used to start then, find no stream, and wait for good: "connected",
  // yet "Connecting…" until the page was reloaded. Now it first asks whether the stream is there, and if not asks
  // again every few seconds, by itself, and starts the moment it is.
  var lastStart = 0, waitingSince = 0, lastTime = -1, movedAt = 0;
  function there(url, then) {
    fetch(url, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { then(r.ok); }).catch(function () { then(false); });
  }
  function later(ms) {
    clearTimeout(timer);
    render();
    if (dev.running && (dev.camera || dev.mic)) timer = setTimeout(start, ms || 3000);
  }
  function start() {
    clearTimeout(timer);
    lastStart = Date.now();
    if (hls) { hls.destroy(); hls = null; }
    if (!dev.running || (!dev.camera && !dev.mic)) { render(); return; }   // poll() starts it when the detector is back
    if (!(window.Hls && window.Hls.isSupported()) && !video.canPlayType("application/vnd.apple.mpegurl")) {
      pictureOnly(); return;
    }
    there(source(), function (ok) {
      if (ok) { attach(); return; }
      if (!onlineUrl) { later(); return; }
      // no lighter copy: an older detector, or one without it (live_online_width 0), if the full feed is there
      there(hlsUrl, function (full) { if (full) { onlineUrl = ""; attach(); } else later(); });
    });
  }

  function attach() {
    if (hls) { hls.destroy(); hls = null; }
    if (window.Hls && window.Hls.isSupported()) {
      // Watched online (through Tailscale Funnel, from a phone...), each piece crosses the internet twice, through a
      // relay: a 2-second cushion ran dry at every small delay and the feed kept stopping to load. Online it plays
      // further behind (about 5 s) with more pieces in hand; on the laptop itself it stays about 2 s behind.
      hls = new window.Hls({
        // pieces behind the newest: online the copy's pieces are 2 s (about 6 s behind), here 1 s (about 2 s)
        liveSyncDurationCount: away ? 3 : 2,
        maxBufferLength: away ? 20 : 30,       // seconds kept ready ahead (at most)
        fragLoadingTimeOut: away ? 20000 : 10000, manifestLoadingTimeOut: away ? 15000 : 10000,
        // no liveMaxLatency: a rewound or paused feed stays where it was put until LIVE is pressed
        backBufferLength: 90,              // older minutes are fetched again when rewound, not kept in memory
        // a busy laptop or Wi-Fi can be late with a piece for a few seconds: wait and ask again before
        // calling the stream lost (the spinner used to flash "reconnecting" while the camera was fine)
        manifestLoadingMaxRetry: 6, levelLoadingMaxRetry: 8, fragLoadingMaxRetry: 8,
        manifestLoadingRetryDelay: 800, levelLoadingRetryDelay: 800, fragLoadingRetryDelay: 800
      });
      var soft = 0;
      hls.on(window.Hls.Events.MANIFEST_PARSED, function () { failures = 0; dropPicture(); play(); });
      hls.on(window.Hls.Events.FRAG_LOADED, function () { soft = 0; });
      hls.on(window.Hls.Events.ERROR, function (_e, data) {
        if (!data.fatal) return;
        // the playlist itself went away (the detector restarted its stream): start over, which waits for it to be
        // back ("carry on" with startLoad would wait for good: there is nothing to carry on from)
        var D = window.Hls.ErrorDetails;
        if ([D.MANIFEST_LOAD_ERROR, D.MANIFEST_LOAD_TIMEOUT, D.MANIFEST_PARSING_ERROR, D.LEVEL_LOAD_ERROR,
             D.LEVEL_LOAD_TIMEOUT, D.LEVEL_EMPTY_ERROR].indexOf(data.details) >= 0) {
          hls.destroy(); hls = null; streamOk = false; later(2000); return;
        }
        if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) { hls.recoverMediaError(); return; }
        // a network hiccup: carry on with the same stream, quietly, twice before starting it again
        if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR && soft < 2 && dev.running && dev.camera) {
          soft++; setTimeout(function () { if (hls) hls.startLoad(); }, 1200); return;
        }
        hls.destroy(); hls = null; retry();
      });
      video.rsClock = function () { return hls ? hls.playingDate : null; };
      video.rsLiveEdge = function () { return hls ? hls.liveSyncPosition : null; };
      hls.loadSource(source());
      hls.attachMedia(video);
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = source();                // Safari plays HLS by itself
      video.addEventListener("loadedmetadata", play, { once: true });
      video.addEventListener("error", retry, { once: true });
    } else {
      pictureOnly();
    }
  }

  // the picture is on screen / waiting for more of it (a pause by the user is not waiting)
  // a short wait (a jump while rewinding, a piece arriving a little late) does not flash the spinner: it appears
  // only when the picture has been waiting for more than half a second, as Apple's players do
  var waitTimer = 0;
  var settled = function () { clearTimeout(waitTimer); waitTimer = 0; if (buffering) { buffering = false; render(); } };
  video.addEventListener("playing", function () { streamOk = true; settled(); render(); });
  // A live feed has no end. An end means the stream it had stopped (the detector shut down, or while starting an
  // older detector served its last run's minutes, which end): wait for the next stream and play it.
  video.addEventListener("ended", function () { streamOk = false; if (hls) { hls.destroy(); hls = null; } later(2000); });
  video.addEventListener("waiting", function () {
    clearTimeout(waitTimer);
    waitTimer = setTimeout(function () { if (video.readyState < 3 && !video.paused) { buffering = true; render(); } }, 500);
  });
  ["pause", "seeked", "canplay", "timeupdate"].forEach(function (n) {
    video.addEventListener(n, function () { if (n !== "timeupdate" || video.readyState >= 3) settled(); });
  });

  render();
  if (dev.running && (dev.camera || dev.mic)) start();
})();
