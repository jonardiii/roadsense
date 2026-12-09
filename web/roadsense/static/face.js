/* Face ID with the laptop's own camera (faceid.py on the website).

   Log in: "Sign in with Face ID" grows into a round camera view, and the Dynamic Island shows the Face ID scan.
   Look at the camera and blink (a blink, so a printed photo held up to the camera does not pass): the browser turns
   what it sees into a face print (128 numbers, never a picture) and the website checks it against the faces set up
   on accounts. Recognised: a tick, and the app opens (two-step sign-in, if it is on, still asks for its code). Not
   recognised within a few seconds, no camera, or "Sign In Another Way": the camera view closes back into the
   button and the email and password are there. It starts only when chosen, as Apple's sign-in on the web does.

   My account / Profile: "Set Up Face ID" opens the camera in the page. Move your head slowly; the ring fills as it
   takes 8 looks, then they are saved.

   The face model (static/faceid: a face finder, the 68 points of a face, and the face print) is loaded only when the
   camera is about to be used, and runs in the browser. The camera needs a secure address: localhost, or https. */
(function () {
  "use strict";
  var KEY = "roadsense-faceid", WAIT_MS = 12000, LOOKS = 8, BLINK_SHUT = 0.82, BLINK_OPEN = 0.9, BLINK_MS = 900;
  var OTHER = "sign in with your email and password, or with Google";
  var ok = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.fetch);
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  // ---------- the glyph the island shows ----------
  window.RSFaceGlyph = function () {
    return '<div class="fid"><svg class="fid-svg" viewBox="0 0 80 80" aria-hidden="true">' +
      '<g class="fid-face" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round">' +
        '<path class="fid-c" d="M8 24V16a8 8 0 0 1 8-8h8M56 8h8a8 8 0 0 1 8 8v8M72 56v8a8 8 0 0 1-8 8h-8M24 72h-8a8 8 0 0 1-8-8v-8"/>' +
        '<path class="fid-eye" d="M28 30v5M52 30v5"/><path class="fid-nose" d="M40 30v13a3 3 0 0 1-3 3h-2"/>' +
        '<path class="fid-mouth" d="M29 54c6 5 16 5 22 0"/></g>' +
      '<circle class="fid-ring" cx="40" cy="40" r="30" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" pathLength="100"/>' +
      '<path class="fid-tick" d="M27 41l9 9 18-19" fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" pathLength="1"/>' +
      '</svg><span class="fid-text">Face ID</span></div>';
  };
  function island(state, text) {
    if (!window.RSIsland) return;
    window.RSIsland.face(state, text);
    var t = document.querySelector("#rs-island .fid-text");
    if (t) t.textContent = text || "Face ID";
  }

  // ---------- the face model, loaded once, when first needed ----------
  // It runs beside the page, in a worker (faceid/worker.js), where the browser can: loading it, readying the graphics
  // card for it and every look then never hold up the page, so the sign-in page opens and Face ID scans without a
  // stutter. Where it can't (no WebGL in a worker), it runs on the page as before.
  var loading = null, worker = null, asks = {}, askId = 0;
  function model(box) {
    if (loading) return loading;
    var lib = new URL(box.getAttribute("data-lib"), location.href).href;
    var base = new URL(box.getAttribute("data-models").split("?")[0], location.href).href;   // (without the ?v= the website adds)
    var beside = window.Worker && window.OffscreenCanvas && window.createImageBitmap
      ? inWorker(lib.replace(/face-api\.js(\?|$)/, "worker.js$1"), lib, base) : Promise.reject(new Error("no worker"));
    loading = beside.catch(function (err) {
      if (window.console) console.info("Face ID runs on the page:", err && err.message);
      return onPage(lib, base);
    });
    loading.catch(function () { loading = null; });
    return loading;
  }
  function inWorker(url, lib, base) {
    return new Promise(function (resolve, reject) {
      var w;
      try { w = new Worker(url); } catch (e) { return reject(e); }
      var give = function (err) { clearTimeout(slow); w.terminate(); reject(err); };
      var slow = setTimeout(function () { give(new Error("the worker took too long")); }, 45000);
      w.onerror = function (e) { if (e.preventDefault) e.preventDefault(); give(new Error(e.message || "worker")); };
      w.onmessage = function (e) {
        if (e.data.type === "failed") return give(new Error(e.data.message));
        if (e.data.type !== "ready") return;
        clearTimeout(slow);
        worker = w;
        w.onmessage = function (e) {
          var a = asks[e.data.id]; if (!a) return;
          delete asks[e.data.id];
          if (e.data.error) a.reject(new Error(e.data.error)); else a.resolve(e.data.list.map(shape));
        };
        w.onerror = function (e) {                     // it stopped: every look waiting is answered, and the page takes over
          if (e.preventDefault) e.preventDefault();
          worker = null; loading = null;
          Object.keys(asks).forEach(function (id) { asks[id].reject(new Error("worker")); delete asks[id]; });
        };
        resolve();
      };
      w.postMessage({ type: "load", lib: lib, base: base });
    });
  }
  function onPage(lib, base) {
    return new Promise(function (resolve, reject) {
      if (window.faceapi) return resolve();
      var sc = document.createElement("script");
      sc.src = lib; sc.async = true; sc.onload = resolve; sc.onerror = function () { reject(new Error("model")); };
      document.head.appendChild(sc);
    }).then(function () {
      var f = window.faceapi;
      return Promise.all([f.nets.tinyFaceDetector.loadFromUri(base), f.nets.faceLandmark68Net.loadFromUri(base),
                          f.nets.faceRecognitionNet.loadFromUri(base)]).then(function () { return f.tf && f.tf.ready ? f.tf.ready() : null; })
        .then(function () {                    // one look at a blank picture, so the first real one is quick
          var c = document.createElement("canvas"); c.width = c.height = 160;
          return Promise.resolve(f.detectSingleFace(c, new f.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.4 })))
            .catch(function () {});           // (a warm-up that fails changes nothing)
        });
    });
  }
  // the worker's answer, in face-api's own shape (as the page's own looks give it)
  function shape(r) {
    return { detection: { score: r.score, box: { x: r.box[0], y: r.box[1], width: r.box[2], height: r.box[3], area: r.box[2] * r.box[3] } },
             landmarks: { positions: r.points.map(function (p) { return { x: p[0], y: p[1] }; }) },
             descriptor: r.descriptor ? new Float32Array(r.descriptor) : undefined };
  }
  // every face in the camera's picture: where it is and its 68 points, and with print, its face print too
  // (crop: look only at that part of the picture, around where the face was a moment ago; what is found is given
  // back in the whole picture's place)
  function faces(video, size, withPrint, crop) {
    if (!video || video.readyState < 2 || !video.videoWidth) return Promise.resolve([]);
    if (worker) {
      var w = worker;
      return (crop ? createImageBitmap(video, crop.x, crop.y, crop.w, crop.h) : createImageBitmap(video)).then(function (bitmap) {
        return new Promise(function (resolve, reject) {
          var id = ++askId;
          asks[id] = { resolve: resolve, reject: reject };
          w.postMessage({ type: "look", id: id, bitmap: bitmap, size: size, print: !!withPrint }, [bitmap]);
        });
      }).then(function (list) {
        if (crop) list.forEach(function (f) {
          var b = f.detection.box; b.x += crop.x; b.y += crop.y;
          f.landmarks.positions.forEach(function (p) { p.x += crop.x; p.y += crop.y; });
        });
        return list;
      });
    }
    if (!window.faceapi) return Promise.reject(new Error("the face model is not loaded"));
    var src = video;
    if (crop) {
      src = cropCanvas || (cropCanvas = document.createElement("canvas"));
      src.width = crop.w; src.height = crop.h;
      src.getContext("2d").drawImage(video, crop.x, crop.y, crop.w, crop.h, 0, 0, crop.w, crop.h);
    }
    var q = window.faceapi.detectAllFaces(src, opts(size)).withFaceLandmarks();
    return Promise.resolve(withPrint ? q.withFaceDescriptors() : q).then(function (list) {
      if (!crop) return list;
      return list.map(function (f) {                  // in the whole picture's place
        var b = f.detection.box;
        return { detection: { score: f.detection.score, box: { x: b.x + crop.x, y: b.y + crop.y, width: b.width, height: b.height, area: b.width * b.height } },
                 landmarks: { positions: f.landmarks.positions.map(function (p) { return { x: p.x + crop.x, y: p.y + crop.y }; }) },
                 descriptor: f.descriptor };
      });
    });
  }
  var cropCanvas = null;
  // start loading the model ahead (when the page is idle, or the pointer comes near the button), so Face ID opens
  // straight onto the camera with nothing to wait for
  function early(el) {
    var go = function () { model(el).catch(function () {}); };
    return go;
  }
  // (well after the page has opened, and when nothing else is going on, so even the graphics card's share of it
  // never meets the opening animation)
  function idle(fn) { setTimeout(function () { (window.requestIdleCallback || function (f) { setTimeout(f, 300); })(fn, { timeout: 4000 }); }, 1500); }
  // Finding the face: a full look first; when nothing is found, a closer look (a smaller input misses a face that
  // is far from the camera). Every face in view is found, so "only one face" can be asked for; the biggest is used.
  function opts(size) { return new window.faceapi.TinyFaceDetectorOptions({ inputSize: size, scoreThreshold: 0.45 }); }
  function find(video, size) { return faces(video, size, true); }
  var lookTurn = 0;
  function look(video) {
    var size = (lookTurn++ % 4 === 3) ? 608 : 416;
    return Promise.resolve(find(video, size)).then(function (list) {
      if (!list.length && size === 416) return find(video, 608);
      return list;
    }).then(function (list) {
      if (!list || !list.length) return null;
      list.sort(function (a, b) { return b.detection.box.area - a.detection.box.area; });
      var r = list[0]; r.count = list.length; return r;
    });
  }
  // Signing in looks quickly, many times a second: only the face and its 68 points (no face print), so a blink,
  // which lasts a tenth of a second or two, is never missed between two looks. The face print is taken now and then.
  // Once the face is found, the next looks are only at the part of the picture around it (where it can only have
  // moved a little): the face is big there, so it is found surely and at once, even from a distance, and each look
  // is several times quicker, so a blink is seen. Every second or so, and whenever it is lost, the whole picture is
  // looked at again (so a second face coming into view is still noticed).
  var track = null, wholeAt = 0, wholeTurn = 0, WHOLE = [416, 224, 608];
  function quick(video) {
    var W = video.videoWidth, H = video.videoHeight, now = performance.now(), crop = null;
    if (track && now - wholeAt < 1000) {
      var side = Math.min(Math.max(track.width, track.height) * 2.4, W, H);
      var cx = track.x + track.width / 2, cy = track.y + track.height / 2;
      var x = Math.round(Math.max(0, Math.min(W - side, cx - side / 2))), y = Math.round(Math.max(0, Math.min(H - side, cy - side / 2)));
      crop = { x: x, y: y, w: Math.round(side), h: Math.round(side) };
    } else wholeAt = now;
    // (the face finder misses a face of some sizes at one input size and finds it at once at another, so the
    // whole-picture looks take turns between three; inside the crop the face is always about the same size)
    var size = crop ? 224 : WHOLE[wholeTurn++ % WHOLE.length];
    return faces(video, size, false, crop).then(function (list) {
      if (!list || !list.length) { track = null; return crop ? quick(video) : null; }
      list.sort(function (a, b) { return b.detection.box.area - a.detection.box.area; });
      var r = list[0]; r.count = list.length;
      track = r.detection.box;
      return r;
    });
  }
  function avg(ps) { var x = 0, y = 0; ps.forEach(function (p) { x += p.x; y += p.y; }); return { x: x / ps.length, y: y / ps.length }; }
  // where the head points, from the 68 points: yaw (side to side) and pitch (up and down)
  function pose(P) {
    var L = avg(P.slice(36, 42)), R = avg(P.slice(42, 48)), nose = P[30], jl = P[0], jr = P[16], chin = P[8];
    var w = Math.hypot(jr.x - jl.x, jr.y - jl.y) || 1, mid = { x: (L.x + R.x) / 2, y: (L.y + R.y) / 2 };
    return { yaw: 2 * (nose.x - (jl.x + jr.x) / 2) / w, pitch: (nose.y - mid.y) / ((chin.y - mid.y) || 1) };
  }
  // how much light falls on the face (0 dark .. 255 bright)
  var shade = document.createElement("canvas"); shade.width = shade.height = 24;
  function light(video, box) {
    try {
      var g = shade.getContext("2d", { willReadFrequently: true });
      g.drawImage(video, box.x, box.y, box.width, box.height, 0, 0, 24, 24);
      var d = g.getImageData(0, 0, 24, 24).data, sum = 0;
      for (var i = 0; i < d.length; i += 4) sum += 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      return sum / (d.length / 4);
    } catch (e) { return 128; }
  }
  // what to ask before a look counts, as an iPhone does ("" when the face is right)
  function check(r, video) {
    if (!r) return "Position your face in the frame";
    if (r.count > 1) return "Only one face, please";
    var b = r.detection.box, W = video.videoWidth || 640, H = video.videoHeight || 480;
    if (b.width < W * 0.2) return "Move closer";
    if (b.width > W * 0.68) return "Move a little farther away";
    var cx = (b.x + b.width / 2) / W, cy = (b.y + b.height / 2) / H;
    if (Math.abs(cx - 0.5) > 0.2 || Math.abs(cy - 0.5) > 0.24) return "Center your face in the frame";
    if (light(video, b) < 55) return "More light is needed";
    return "";
  }
  // how open the eyes are (the eye aspect ratio from the 68 points): about .3 open, under .2 closed
  function eyes(points) {
    function d(a, b) { return Math.hypot(a.x - b.x, a.y - b.y); }
    function one(p) { return (d(p[1], p[5]) + d(p[2], p[4])) / (2 * d(p[0], p[3]) || 1); }
    return (one(points.slice(36, 42)) + one(points.slice(42, 48))) / 2;
  }

  // ---------- the camera ----------
  function camera(video) {
    return navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } } })
      .then(function (stream) {
        video.srcObject = stream;
        return new Promise(function (resolve) {
          var done = function () { resolve(stream); };
          video.addEventListener("playing", done, { once: true });
          video.addEventListener("loadeddata", done, { once: true });
          var p = video.play(); if (p && p.then) p.then(done, function () {});
        });
      });
  }
  function stop(video) {
    var st = video && video.srcObject;
    if (st) st.getTracks().forEach(function (t) { t.stop(); });
    if (video) video.srcObject = null;
  }

  // ---------- one thing opening out of another (the button and the camera view), as Apple's views do ----------
  /* The button itself opens into the camera view and closes back into it, as a button does on an iPhone (a container
     transform): the button's own glass shape grows on the zoom spring (the same one the "Forgot Password?" and
     "Create Account" pills use) to the size of the camera view and rounds off, while the button's words fade out
     and the camera view fades in on top of it, growing with it; then the glass melts into the card. Closing is the
     same backwards: the camera view fades while the glass shape comes back and shrinks into the button, and the
     button's words return as it lands, with the pills' small squeeze. Everything is drawn live (no pictures of glass,
     nothing stretched or cut), so no piece of the camera view is ever left on the button. The rest of the card fades
     out or back in, and the card's height follows on the same spring. */
  var KEEP_STYLE = ["display", "flex-direction", "align-items", "justify-items", "justify-content", "place-items", "gap",
                    "row-gap", "column-gap", "padding-top", "padding-right", "padding-bottom", "padding-left",
                    "grid-template-columns", "grid-template-rows", "text-align", "font-size", "line-height", "color"];
  function layoutOf(el) {                               // its layout now (before the page changes it)
    var cs = getComputedStyle(el), o = {};
    KEEP_STYLE.forEach(function (k) { o[k] = cs.getPropertyValue(k); });
    return o;
  }
  // a stand-in for an element, inside the card at the same place, keeping its own layout (and the camera's last
  // frame, drawn in, in place of the video)
  function standIn(el, r, was, host) {
    var g = el.cloneNode(true), cs = was || layoutOf(el);
    g.removeAttribute("id"); g.setAttribute("aria-hidden", "true"); g.removeAttribute("hidden");
    var v0 = el.querySelector("video"), v1 = g.querySelector("video");
    if (v0 && v1) {
      var still = document.createElement("canvas");
      still.className = v0.className; still.width = v0.videoWidth || 2; still.height = v0.videoHeight || 2;
      try { still.getContext("2d").drawImage(v0, 0, 0, still.width, still.height); } catch (e) {}
      v1.parentNode.replaceChild(still, v1);
    }
    KEEP_STYLE.forEach(function (k) { g.style.setProperty(k, cs[k]); });
    place(g, r, host);
    g.classList.add("fid-ghost");
    return g;
  }
  function place(g, r, host) {
    g.style.position = "absolute"; g.style.margin = "0"; g.style.boxSizing = "border-box";
    g.style.left = r.left + "px"; g.style.top = r.top + "px"; g.style.width = r.width + "px"; g.style.height = r.height + "px";
    g.style.pointerEvents = "none";
    host.appendChild(g);
  }
  function bob(btn) {                                   // the pills' squeeze as they take a page back (style.css)
    btn.classList.add("rs-arrive");
    setTimeout(function () { btn.classList.remove("rs-arrive"); }, 900);
  }
  /* On the sign-in card, Face ID opens and closes exactly as "Forgot Password?" and "Create Account" do (the same
     classes, the same spring, the same timing: style.css, "The pages before signing in"): the Face ID card grows out
     of the button you pressed while the sign-in card cross-fades away under it, and "Sign In Another Way" shrinks
     the Face ID card back into the button, which gives the pills' little squeeze as it catches it. The card is
     morphed whole by the browser; the button itself is never stretched (a clear stand-in sits over it). */
  var VT = !!(document.startViewTransition && window.CSS && CSS.supports && CSS.supports("view-transition-name", "a"));
  var zooming = null;
  function ghostAt(el) {
    var r = window.rsRestRect ? window.rsRestRect(el) : el.getBoundingClientRect();
    if (window.rsGhost) return window.rsGhost(r);
    var g = document.createElement("div");
    g.className = "vt-ghost";
    g.style.cssText = "left:" + r.left + "px;top:" + r.top + "px;width:" + r.width + "px;height:" + r.height + "px";
    document.body.appendChild(g);
    return g;
  }
  function cardZoom(from, to, card, change) {
    var d = document.documentElement, opening = from.matches("button, .btn"), btn = opening ? from : to;
    var kind = opening ? "vt-open" : "vt-back", ghost = null, vt;
    // closing: the camera's last frame is drawn in over the video, so the card that shrinks shows your face, not a
    // black circle (a live video is not always kept in the browser's picture of the card)
    var still = null, v = !opening && card.querySelector("video");
    if (v && v.videoWidth && v.readyState >= 2) {
      still = document.createElement("canvas");
      still.className = v.className; still.width = v.videoWidth; still.height = v.videoHeight;
      still.setAttribute("aria-hidden", "true");
      try { still.getContext("2d").drawImage(v, 0, 0, still.width, still.height); v.parentNode.insertBefore(still, v.nextSibling); }
      catch (e) { still = null; }
    }
    if (opening) { ghost = ghostAt(btn); ghost.style.viewTransitionName = "rs-card"; }
    else card.style.viewTransitionName = "rs-card";
    // the Dynamic Island is left out of the zoom: it opens and closes live, at once, on its own spring (style.css),
    // instead of being frozen into the page's picture and cross-faded with it (which made it lag)
    // (so are the notifications at the top: a banner showing when Face ID is chosen stays in front, live, moving
    // down under the island, instead of being caught behind the card and then jumping to the front at the end)
    var isl = function () {
      var el = document.getElementById("rs-island"), bn = document.getElementById("banners");
      if (el) el.style.viewTransitionName = "rs-island";
      if (bn) bn.style.viewTransitionName = "rs-banners";
    };
    isl();
    d.classList.remove("vt-open", "vt-back");
    d.classList.add(kind, "vt-pub");
    card.style.animation = "none";                      // (its entrance has played; it must not play again)
    var tidy = function () {
      if (ghost) { ghost.style.viewTransitionName = ""; ghost.remove(); ghost = null; }
      if (zooming !== vt) return;                       // a newer open or close is running: it owns the rest
      zooming = null;
      ["rs-island", "banners"].forEach(function (id) { var el = document.getElementById(id); if (el) el.style.viewTransitionName = ""; });
      d.classList.remove("vt-open", "vt-back", "vt-pub");
      card.style.viewTransitionName = "";
    };
    try {
      vt = document.startViewTransition(function () {
        if (ghost) { ghost.style.viewTransitionName = ""; ghost.remove(); ghost = null; }
        if (still) { still.remove(); still = null; }
        card.style.viewTransitionName = "";
        change();
        if (opening) card.style.viewTransitionName = "rs-card";
        else { ghost = ghostAt(btn); ghost.style.viewTransitionName = "rs-card"; }
        isl();                                          // (it may have been made just now, by the Face ID scan)
      });
    } catch (e) {
      if (still) still.remove();
      tidy(); d.classList.remove("vt-open", "vt-back", "vt-pub"); card.style.viewTransitionName = "";
      ["rs-island", "banners"].forEach(function (id) { var el = document.getElementById(id); if (el) el.style.viewTransitionName = ""; });
      change(); return Promise.resolve();
    }
    zooming = vt;
    vt.ready.catch(function () {});
    if (!opening) setTimeout(function () { bob(btn); }, 260);
    return vt.finished.then(tidy, tidy);
  }
  function morph(from, to, change) {
    var card = from && from.closest(".auth-card, .panel");
    if (calm || !from || !to || !card) { change(); return Promise.resolve(); }
    if (VT && card.classList.contains("auth-card")) return cardZoom(from, to, card, change);
    if (!from.animate) { change(); return Promise.resolve(); }
    return slide(from, to, card, change);
  }
  /* In a panel (My Account, a driver's Profile), Face ID's set-up opens and closes as an expanding section does in
     Apple's Settings: the panel's height eases to its new size on Apple's sheet curve, which never goes past it (so
     nothing below the panel bounces); what is leaving fades out where it was, and what is coming fades in, growing a
     little out of the place of what it replaces. Closing is the same, backwards: the camera view fades, the panel
     eases shut, and the button fades back in place, with nothing popping in at the end. */
  var EASE = "cubic-bezier(.32, .72, 0, 1)";
  window.rsSlide = function (from, to, card, change) {
    if (calm || !from || !from.animate) { change(); return Promise.resolve(); }
    return slide(from, to, card, change);
  };
  function slide(from, to, card, change) {
    var T = 460, opening = from.matches("button, .btn");
    var staticCard = getComputedStyle(card).position === "static";
    if (staticCard) card.style.position = "relative";
    function rel(el) {
      var r = el.getBoundingClientRect(), c = card.getBoundingClientRect();
      return { left: r.left - c.left - card.clientLeft, top: r.top - c.top - card.clientTop, width: r.width, height: r.height };
    }
    var h0 = card.getBoundingClientRect().height, fr = rel(from), later = typeof to === "function";
    var kids = Array.prototype.filter.call(card.querySelectorAll(":scope > *, .faceid > *, .faceid-actions"), function (el) {
      return !el.classList.contains("fid-ghost") && el !== from && !el.contains(from) && !from.contains(el) &&
             (later || (el !== to && !el.contains(to) && !to.contains(el)));
    });
    var shown = kids.map(function (el) { return el.getClientRects().length > 0; });
    var before = kids.map(function (el, i) { return shown[i] ? rel(el) : null; });
    var looks = kids.map(function (el, i) { return shown[i] ? layoutOf(el) : null; });
    var going = standIn(from, fr, null, card);          // (the camera view keeps its last frame as it goes)
    going.style.zIndex = "3";
    change();
    if (later) to = to();
    var tr = rel(to), h1 = card.getBoundingClientRect().height, runs = [];
    if (!tr.width || !tr.height) { going.remove(); if (staticCard) card.style.position = ""; return Promise.resolve(); }
    // what leaves: a quick fade where it was (the camera view also eases back a touch as it goes)
    runs.push(going.animate(opening ? [{ opacity: 1 }, { opacity: 0 }]
                                    : [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(.96)" }],
                            { duration: opening ? 160 : 220, easing: "ease-out", fill: "forwards" }));
    // what comes: fades in, growing a little out of the place of what it replaces
    var ox = (fr.left + fr.width / 2) - tr.left, oy = (fr.top + fr.height / 2) - tr.top;
    to.style.transformOrigin = ox.toFixed(1) + "px " + oy.toFixed(1) + "px";
    runs.push(to.animate([{ opacity: 0, transform: "scale(" + (opening ? .9 : .96) + ")" }, { opacity: 1, transform: "none" }],
                         { duration: T - 60, delay: opening ? 60 : 160, easing: EASE, fill: "backwards" }));
    // the rest of the panel: what left fades out where it was; what came back fades in
    kids.forEach(function (el, i) {
      var now = el.getClientRects().length > 0;
      if (shown[i] && !now) {
        var g = standIn(el, before[i], looks[i], card);
        g.style.zIndex = "1";
        g.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 160, easing: "ease-out", fill: "forwards" })
          .finished.then(function () { g.remove(); }, function () { g.remove(); });
      } else if (!shown[i] && now) {
        runs.push(el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: T - 120, delay: 120, easing: "ease-out", fill: "backwards" }));
      }
    });
    // and the panel's height eases to its new size (never past it)
    if (Math.abs(h1 - h0) > 1) {
      card.style.overflow = "clip";
      runs.push(card.animate([{ height: h0 + "px" }, { height: h1 + "px" }], { duration: T, easing: EASE }));
    }
    return Promise.all(runs.map(function (r) { return r.finished.catch(function () {}); })).then(function () {
      going.remove();
      to.style.transformOrigin = "";
      card.style.overflow = "";
      if (staticCard) card.style.position = "";
    });
  }

  /* Two-Factor Authentication opens and closes the same way (slide, above): "Set Up Two-Factor Authentication" and
     "Cancel" are sent in the background, and the panel eases to what the server sends back (the code to scan, or the
     button again) instead of the whole page reloading. If anything goes wrong, the form is simply sent as before. */
  var two = document.getElementById("two-step");
  if (two && window.fetch && window.DOMParser) two.addEventListener("submit", function (e) {
    var form = e.target, act = form.getAttribute("action") || "";
    if (!/\/two-step\/(start|cancel)$/.test(act)) return;          // (Turn On and Turn Off go as usual)
    e.preventDefault();
    if (two.rsBusy) return;
    two.rsBusy = true;
    var from = e.submitter || form.querySelector("button"), opening = /start$/.test(act);
    fetch(act, { method: "POST", body: new FormData(form), credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
      .then(function (html) {
        var fresh = new DOMParser().parseFromString(html, "text/html").getElementById("two-step");
        if (!fresh) throw new Error("no panel");
        var head = two.querySelector(":scope > h2"), body = document.createElement("div");
        body.className = "two-step-body";
        Array.prototype.slice.call(fresh.children).forEach(function (n) { if (n.tagName !== "H2") body.appendChild(document.importNode(n, true)); });
        var swap = function () {
          Array.prototype.slice.call(two.children).forEach(function (n) { if (n !== head && !n.classList.contains("fid-ghost")) n.remove(); });
          two.appendChild(body);
        };
        var go = window.rsSlide ? window.rsSlide(from, function () { return body; }, two, swap) : (swap(), Promise.resolve());
        return go.then(function () {
          while (body.firstChild) two.insertBefore(body.firstChild, body);  // (then just as the server draws it)
          body.remove();
          var code = opening && two.querySelector("#setup-code");
          if (code) code.focus({ preventScroll: true });
        });
      })
      .then(function () { two.rsBusy = false; }, function () { two.rsBusy = false; form.submit(); });
  });

  function post(url, csrf, extra) {
    var body = new FormData();
    body.append("csrf_token", csrf);
    for (var k in extra || {}) body.append(k, extra[k]);
    return fetch(url, { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { return r.json().then(function (j) { j._status = r.status; return j; }); });
  }
  function ring(el, part) { if (el) el.style.setProperty("--fid-done", Math.max(0, Math.min(1, part)).toFixed(3)); }
  function print(desc) { return Array.prototype.map.call(desc, function (x) { return +x.toFixed(6); }); }

  // ---------- signing in ----------
  var box = document.querySelector("[data-faceid-login]");
  if (box) (function () {
    var card = box.closest(".auth-card"), btn = box.querySelector(".faceid-btn"), note = box.querySelector(".faceid-note");
    var stage = box.querySelector(".faceid-stage"), back = box.querySelector(".faceid-password"), say = box.querySelector(".faceid-say");
    var video = box.querySelector(".faceid-video"), cam = box.querySelector(".faceid-cam"), csrf = box.getAttribute("data-csrf");
    var run = 0;                                         // which attempt is current (a closed one stops itself)
    if (!ok) { box.hidden = true; return; }
    box.hidden = false;
    btn.addEventListener("click", function () { start(); });
    ["pointerenter", "focus", "touchstart"].forEach(function (n) { btn.addEventListener(n, early(box), { once: true, passive: true }); });
    if (back) back.addEventListener("click", function () { close(""); });
    // As Apple's sign-in on the web: the page opens as a sign-in page (email and password, Google, Face ID), and Face
    // ID starts only when "Sign in with Face ID" is chosen; the camera never turns on by itself. Where Face ID was
    // used before, the model is loaded while the page waits, so choosing it opens straight onto the camera.
    // (?faceid=1, sent on purpose, still starts it.)
    var asked = /[?&]faceid=1/.test(location.search), remembered = false;
    try { remembered = localStorage.getItem(KEY) === "1"; } catch (e) {}
    if (asked) { idle(early(box)); setTimeout(start, 380); }
    else if (remembered) idle(early(box));

    var showing = false;                                // Face ID chosen (its view open or opening)
    function close(why) {                               // back to the password, closing into the button
      if (!showing) return;                             // (pressed twice, or already closing)
      showing = false;
      run++;
      island(null);
      morph(stage, btn, function () {                   // (its stand-in takes the camera's last frame first)
        stop(video);
        cam.classList.remove("live", "seen", "done");
        card.classList.remove("faceid-on");
        if (note) { note.textContent = why || ""; note.hidden = !why; }
      }).then(function () {
        var email = document.getElementById("email");
        if (email && why !== null) email.focus();
      });
    }
    function fail(why) {
      window.RSIsland && island("fail", "Not Recognized");
      setTimeout(function () { island(null); close(why); }, 900);
    }
    function start() {
      if (showing || card.classList.contains("faceid-on")) return;
      showing = true;
      var me = ++run;
      track = null;                                     // (find the face afresh)
      if (note) note.hidden = true;
      say.textContent = "Look at the camera";
      ring(cam, 0);
      var opened = morph(btn, stage, function () { card.classList.add("faceid-on"); });
      island("scan", "Face ID");
      var began = 0, blinked = false, open = false, base = 0, prints = [], asking = false, lastAsk = 0;
      var camP = camera(video);
      // you see yourself the moment the camera is on; the model (already loading) joins in behind it
      camP.then(function () { if (me === run) cam.classList.add("live"); }, function () {});
      Promise.all([opened.then(function () { return model(box); }), camP]).then(function () {
        if (me !== run) { stop(video); return; }
        cam.classList.add("live");
        began = performance.now();
        step();
      }, function (err) {
        if (me !== run) return;
        if (window.console) console.warn("Face ID:", err);
        camP.then(function () { stop(video); }, function () {});     // never leave the camera on
        island(null);
        close(err && (err.name === "NotAllowedError" || err.name === "SecurityError")
          ? "Camera access is off for this site. Allow it in your browser, or " + OTHER + "."
          : err && err.name === "NotFoundError" ? "No camera was found. Please " + OTHER + "."
          : "Face ID couldn't start. Please " + OTHER + ".");
      });

      var dipAt = -1e9, lastPrint = 0, printing = false, opens = [];
      function step() {
        if (me !== run) return;
        if (performance.now() - began > WAIT_MS) {
          fail(blinked ? "Face not recognized. Try again, or " + OTHER + "." : "No blink was seen. Try again, or " + OTHER + ".");
          return;
        }
        quick(video).then(function (r) {
          if (me !== run) return;
          var why = check(r, video), now = performance.now();
          // a blink: the eyes dip well below this person's usual open level and open again within a moment. The usual
          // level is taken from the last looks (not the widest ever seen, which one jumpy look could set too high, so
          // that the eyes never seemed to open again). A blink counts whenever one face is seen, even while the
          // page is still asking to move closer or to center it.
          if (r && r.count === 1 && !blinked) {
            var e = eyes(r.landmarks.positions);
            if (e > 0.12) { opens.push(e); if (opens.length > 14) opens.shift(); }
            if (opens.length >= 4) {
              base = opens.slice().sort(function (a, b) { return a - b; })[Math.floor(opens.length * 0.7)];
              if (e < base * BLINK_SHUT) dipAt = now;
              else if (e > base * BLINK_OPEN && now - dipAt < BLINK_MS) { blinked = true; lastPrint = 0; }
            }
          }
          if (r && !why) {
            cam.classList.add("seen");
            // a blink: the eyes dip well below this person's own open level and open again within a moment (relative,
            // so it works for any eyes, glasses and camera; a dip that fell between two looks still counts when the
            // eyes are seen partly closed and then open)
            say.textContent = blinked ? "Look at the camera" : "Now blink";
            // a face print now and then, facing the camera: back to back once the blink is seen, and only now and then
            // before it (each one holds up the quick looks for a moment, and a blink could slip by meanwhile)
            if (!printing && now - lastPrint > (blinked ? 450 : 2000) && Math.abs(pose(r.landmarks.positions).yaw) < 0.35) {
              printing = true; lastPrint = now;
              faces(video, 416, true).then(function (list) {
                var f = (list || []).reduce(function (a, b) { return !a || b.detection.score > a.detection.score ? b : a; }, null);   // the surest face
                printing = false;
                if (me !== run || !f) return;
                prints.push(print(f.descriptor)); if (prints.length > 4) prints.shift();
                if (blinked && !asking && performance.now() - lastAsk > 600) ask();
              }, function () { printing = false; });
            }
          } else {
            cam.classList.remove("seen");
            say.textContent = why;
          }
          requestAnimationFrame(step);
        }, function (err) { if (window.console) console.warn("Face ID:", err); if (me === run) requestAnimationFrame(step); });
      }
      function ask() {
        asking = true; lastAsk = performance.now();
        post(box.getAttribute("data-login"), csrf, { prints: JSON.stringify(prints) }).then(function (j) {
          asking = false;
          if (me !== run) return;
          if (j.ok) {
            run++;                                      // done: stop looking
            try { localStorage.setItem(KEY, "1"); } catch (e) {}
            cam.classList.add("done"); ring(cam, 1);
            say.textContent = "Signed in";
            island("ok", "Signed In");
            setTimeout(function () { stop(video); location.href = j.next; }, 650);
          } else if (!j.keep) {
            fail(j.error || "Face not recognized. Try again, or " + OTHER + ".");
          }
        }, function () { asking = false; });
      }
    }
  })();

  // ---------- setting it up (My account / Profile), as an iPhone does ----------
  /* A ring of ticks around the camera. First the face has to be right (in the frame, near enough, alone, in good
     light). Then "Move your head slowly to complete the circle": the ticks on the side the head turns to light up and
     stretch out, following the head round, and a face print is taken in each direction. Two circles, as an iPhone
     asks for, then the prints are saved. */
  var TICKS = 60;
  function ticks(cam) {
    var svg = cam.querySelector(".fid-ticks");
    if (svg) { Array.prototype.forEach.call(svg.children, function (l) { l.classList.remove("on"); }); return svg; }
    var NS = "http://www.w3.org/2000/svg";
    svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "fid-ticks"); svg.setAttribute("viewBox", "-110 -110 220 220"); svg.setAttribute("aria-hidden", "true");
    for (var i = 0; i < TICKS; i++) {
      var l = document.createElementNS(NS, "line");
      l.setAttribute("x1", "92"); l.setAttribute("x2", "112"); l.setAttribute("y1", "0"); l.setAttribute("y2", "0");
      l.setAttribute("transform", "rotate(" + (i * 360 / TICKS) + ")");
      svg.appendChild(l);
    }
    cam.appendChild(svg);
    return svg;
  }
  var setup = document.querySelector("[data-faceid-setup]");
  if (setup) (function () {
    var add = setup.querySelector(".faceid-add"), msg = setup.querySelector(".faceid-msg"), csrf = setup.getAttribute("data-csrf");
    var enrol = setup.querySelector(".faceid-enrol"), actions = setup.querySelector(".faceid-actions"), cancel = setup.querySelector(".faceid-cancel");
    var video = setup.querySelector(".faceid-video"), cam = setup.querySelector(".faceid-cam"), say = setup.querySelector(".faceid-say");
    var run = 0;
    if (!add) return;                                   // (both appearances are set up: nothing to add)
    // the alternate appearance (a second look: glasses, a cap...), as on an iPhone, but after the account's password
    var altUrl = add.getAttribute("data-alt"), altOk = false, pwBox = setup.querySelector(".faceid-pw");
    var pwIn = pwBox && pwBox.querySelector("input"), note = setup.querySelector(".faceid-alt-note"), addText = add.textContent;
    if (!ok) { add.disabled = true; msg.textContent = "Face ID needs a camera and a secure address (localhost or https)."; msg.hidden = false; return; }
    function done(text, isError) {
      run++;
      island(null);
      morph(enrol, add, function () { stop(video); enrol.hidden = true; actions.hidden = false; if (note) note.hidden = false; cam.classList.remove("live", "seen", "done"); });
      if (text) { msg.textContent = text; msg.hidden = false; msg.classList.toggle("bad", !!isError); }
    }
    cancel.addEventListener("click", function () { done(""); });
    ["pointerenter", "focus", "touchstart"].forEach(function (n) { add.addEventListener(n, early(setup), { once: true, passive: true }); });
    function askPassword() {
      if (pwBox.hidden) {                               // first press: the password field opens beside the button
        pwBox.hidden = false; msg.hidden = true; add.textContent = "Continue"; pwIn.focus(); return;
      }
      // (the field's glass bubble, validity.js, as for any field left empty; and a shake for a wrong password, as a Mac does)
      if (!pwIn.value) { if (window.rsWarn) window.rsWarn(pwIn, "Enter your password."); else pwIn.focus(); return; }
      add.disabled = true;
      post(altUrl, csrf, { password: pwIn.value }).then(function (j) {
        add.disabled = false;
        if (!j.ok) {
          pwIn.value = "";
          if (window.rsWarn) window.rsWarn(pwIn, j.message || "Incorrect password.", true);
          else { msg.textContent = j.message || "Incorrect password."; msg.hidden = false; msg.classList.add("bad"); pwIn.focus(); }
          return;
        }
        altOk = true; pwIn.value = ""; pwBox.hidden = true; add.textContent = addText;
        begin();
      }, function () { add.disabled = false; msg.textContent = "Check the connection and try again."; msg.hidden = false; msg.classList.add("bad"); });
    }
    if (pwIn) pwIn.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); add.click(); } });
    add.addEventListener("click", function () {
      if (altUrl && !altOk) return askPassword();
      begin();
    });
    function begin() {
      var me = ++run, ring = ticks(cam), lines = ring.children;
      var looks = [], pass = 1, base = null, frames = [], shot = {}, lastShot = 0, passBegan = 0, lit = 0, pause = 0, sm = { x: 0, y: 0 };
      msg.hidden = true;
      say.textContent = "Position your face in the frame";
      cam.classList.add("enrolling");
      var opened = morph(add, enrol, function () { actions.hidden = true; if (note) note.hidden = true; enrol.hidden = false; });
      island("scan", "Face ID");
      // the camera starts once the panel has opened: starting it ties up the page for a moment, which made the
      // opening stall and then jump (the ring shows first, and the camera comes up in it, as on an iPhone)
      var camP = opened.then(function () { return me === run ? camera(video) : Promise.reject(new Error("cancelled")); });
      camP.then(function () { if (me === run) cam.classList.add("live"); }, function () {});
      Promise.all([opened.then(function () { return model(setup); }), camP]).then(function () {
        if (me !== run) { stop(video); return; }
        cam.classList.add("live");
        step();
      }, function (err) {
        if (me !== run) return;
        if (window.console) console.warn("Face ID:", err);
        camP.then(function () { stop(video); }, function () {});
        done(err && err.name === "NotAllowedError" ? "Camera access is off for this site. Allow it in the browser and try again."
             : err && err.name === "NotFoundError" ? "No camera was found." : "Face ID couldn't start. Try again.", true);
      });
      function light_up(angle) {                        // the ticks around this direction (30° of the circle)
        var at = Math.round(((angle * 180 / Math.PI) + 360) % 360 / (360 / TICKS));
        for (var k = -2; k <= 2; k++) {
          var l = lines[(at + k + TICKS) % TICKS];
          if (!l.classList.contains("on")) { l.classList.add("on"); lit++; }
        }
      }
      function nextPass() {
        if (pass === 1) {
          pass = 2; base = null; frames = []; lit = 0; sm = { x: 0, y: 0 }; pause = performance.now() + 1400;
          say.textContent = "First Face ID scan complete";
          island("ok", "First Scan");
          setTimeout(function () {
            if (me !== run) return;
            Array.prototype.forEach.call(lines, function (l) { l.classList.remove("on"); });
            island("scan", "Face ID");
            say.textContent = "Move your head slowly to complete the circle again";
          }, 1200);
        } else save();
      }
      function step() {
        if (me !== run) return;
        if (performance.now() < pause) { requestAnimationFrame(step); return; }
        look(video).then(function (r) {
          if (me !== run) return;
          var why = check(r, video), now = performance.now();
          if (why) { cam.classList.remove("seen"); say.textContent = why; return requestAnimationFrame(step); }
          cam.classList.add("seen");
          var pz = pose(r.landmarks.positions);
          if (!base) {                                  // a few straight looks first: where "straight" is for this face
            frames.push(pz);
            if (frames.length === 1 && pass === 1) say.textContent = "Hold still…";
            if (frames.length >= 4) {
              base = { yaw: avg(frames.map(function (f) { return { x: f.yaw, y: 0 }; })).x,
                       pitch: avg(frames.map(function (f) { return { x: f.pitch, y: 0 }; })).x };
              looks.push(print(r.descriptor));
              passBegan = now;
              say.textContent = pass === 1 ? "Move your head slowly to complete the circle" : "Move your head slowly to complete the circle again";
            }
            return requestAnimationFrame(step);
          }
          // which way the head points, as seen in the mirror-like picture
          // (smoothed over a few looks, so the jitter of the points never lights a tick by itself)
          var rx = -(pz.yaw - base.yaw), ry = (pz.pitch - base.pitch) * 1.8;
          sm.x = sm.x * 0.55 + rx * 0.45; sm.y = sm.y * 0.55 + ry * 0.45;
          var dx = sm.x, dy = sm.y, mag = Math.hypot(dx, dy);
          if (mag > 0.12) {
            var angle = Math.atan2(dy, dx);
            light_up(angle);
            var sector = pass + ":" + Math.floor((((angle * 180 / Math.PI) + 360) % 360) / 45);
            if (!shot[sector] && now - lastShot > 220) { shot[sector] = 1; lastShot = now; looks.push(print(r.descriptor)); }
          }
          var full = lit >= TICKS - 6;
          // (a camera that sees small turns badly: after 30 s, most of the circle and enough looks will do)
          var enough = now - passBegan > 30000 && lit >= TICKS * 0.6 && Object.keys(shot).filter(function (k) { return k[0] === String(pass); }).length >= 4;
          if (full || enough) return nextPass();
          requestAnimationFrame(step);
        }, function (err) { if (window.console) console.warn("Face ID:", err); if (me === run) requestAnimationFrame(step); });
      }
      function save() {
        say.textContent = "Saving…";
        post(setup.getAttribute("data-add"), csrf, { prints: JSON.stringify(looks.slice(0, 24)), alt: altUrl ? "1" : "" }).then(function (j) {
          if (me !== run) return;
          if (!j.ok) {
            if (j._status === 403) altOk = false;       // (the password's few minutes ran out: asked again)
            island("fail", "Try Again"); setTimeout(function () { done(j.message || "Face ID couldn't be set up. Try again.", true); }, 900); return;
          }
          try { localStorage.setItem(KEY, "1"); } catch (e) {}
          cam.classList.add("done"); say.textContent = altUrl ? "Alternate appearance is set up" : "Face ID is now set up";
          island("ok", "Face ID Is On");
          stop(video);
          setTimeout(function () { island(null); location.reload(); }, 1300);
        }, function () { done("Face ID couldn't be saved. Check the connection and try again.", true); });
      }
    }
  })();
})();
