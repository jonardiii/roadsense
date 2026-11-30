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
  var loading = null;
  function model(box) {
    if (loading) return loading;
    var lib = box.getAttribute("data-lib"), base = box.getAttribute("data-models").split("?")[0];   // (without the ?v= the website adds)
    loading = new Promise(function (resolve, reject) {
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
    loading.catch(function () { loading = null; });
    return loading;
  }
  // start loading the model ahead (when the page is idle, or the pointer comes near the button), so Face ID opens
  // straight onto the camera with nothing to wait for
  function early(el) {
    var go = function () { model(el).catch(function () {}); };
    return go;
  }
  function idle(fn) { (window.requestIdleCallback || function (f) { setTimeout(f, 600); })(fn); }
  // Finding the face: a full look first; when nothing is found, a closer look (a smaller input misses a face that
  // is far from the camera). Every face in view is found, so "only one face" can be asked for; the biggest is used.
  function opts(size) { return new window.faceapi.TinyFaceDetectorOptions({ inputSize: size, scoreThreshold: 0.45 }); }
  function find(video, size) { return window.faceapi.detectAllFaces(video, opts(size)).withFaceLandmarks().withFaceDescriptors(); }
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
  function quick(video) {
    return Promise.resolve(window.faceapi.detectAllFaces(video, opts(320)).withFaceLandmarks()).then(function (list) {
      if (!list || !list.length) return null;
      list.sort(function (a, b) { return b.detection.box.area - a.detection.box.area; });
      var r = list[0]; r.count = list.length; return r;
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
  /* One thing opening out of another, as Apple's views do: the button grows into the camera view, and the camera
     view closes back into the button. A picture of what is closing flies to the new place and fades; what is opening
     comes from the old place to its own; the card's height follows on the same spring. (Done by hand, not by the
     browser's view transitions, which stretched the tall camera view into the button's shape and left it behind.) */
  function morph(from, to, change) {
    var card = from && from.closest(".auth-card, .panel");
    if (calm || !from || !to || !from.animate) { change(); return Promise.resolve(); }
    var spring = getComputedStyle(document.documentElement).getPropertyValue("--spring-zoom").trim() || "ease";
    var T = 560;
    var fr = from.getBoundingClientRect(), h0 = card ? card.getBoundingClientRect().height : 0;
    // a picture of what is closing (the camera's last frame drawn in, as the camera itself stops)
    var ghost = from.cloneNode(true);
    ghost.removeAttribute("id"); ghost.setAttribute("aria-hidden", "true");
    var v0 = from.querySelector("video"), v1 = ghost.querySelector("video");
    if (v0 && v1) {
      var still = document.createElement("canvas");
      still.className = v0.className; still.width = v0.videoWidth || 2; still.height = v0.videoHeight || 2;
      try { still.getContext("2d").drawImage(v0, 0, 0, still.width, still.height); } catch (e) {}
      v1.parentNode.replaceChild(still, v1);
    }
    ghost.style.cssText = "position:fixed;margin:0;left:" + fr.left + "px;top:" + fr.top + "px;width:" + fr.width + "px;height:" +
      fr.height + "px;z-index:60;pointer-events:none;transform-origin:0 0;display:" + getComputedStyle(from).display;
    ghost.classList.add("fid-ghost");
    document.body.appendChild(ghost);
    change();
    var tr = to.getBoundingClientRect(), h1 = card ? card.getBoundingClientRect().height : 0;
    if (!tr.width || !tr.height) { ghost.remove(); return Promise.resolve(); }
    // a onto b, scaled evenly (nothing stretched), centre on centre
    function fit(a, b) {
      var k = Math.min(b.width / a.width, b.height / a.height);
      var tx = b.left + b.width / 2 - a.left - k * a.width / 2, ty = b.top + b.height / 2 - a.top - k * a.height / 2;
      return "translate(" + tx.toFixed(1) + "px," + ty.toFixed(1) + "px) scale(" + k.toFixed(4) + ")";
    }
    var runs = [];
    // the closing one flies into the new place and fades
    var opening = tr.width * tr.height > fr.width * fr.height * 1.5;
    if (opening) {
      ghost.style.transformOrigin = "50% 50%";
      // a small button opening into something big: its picture only gives way (a big stretched copy of the button
      // behind the new view is what showed through before)
      runs.push(ghost.animate([{ transform: "none", opacity: 1 }, { transform: "scale(1.06)", opacity: 0 }],
                              { duration: 140, easing: "ease-out", fill: "forwards" }));
    } else {
      runs.push(ghost.animate([{ transform: "none" }, { transform: fit(fr, tr) }], { duration: T, easing: spring, fill: "forwards" }));
      runs.push(ghost.animate([{ opacity: 1 }, { opacity: 0 }], { duration: T * 0.45, easing: "ease-out", fill: "forwards" }));
    }
    // the opening one comes from the old place
    to.style.transformOrigin = "0 0";
    runs.push(to.animate([{ transform: fit(tr, fr) }, { transform: "none" }], { duration: T, easing: spring }));
    runs.push(to.animate([{ opacity: 0 }, { opacity: 0, offset: .15 }, { opacity: 1 }], { duration: T * 0.6, easing: "ease-out" }));
    // and the card's height follows
    if (card && Math.abs(h1 - h0) > 1) {
      card.style.overflow = "clip";
      runs.push(card.animate([{ height: h0 + "px" }, { height: h1 + "px" }], { duration: T, easing: spring }));
    }
    return Promise.all(runs.map(function (r) { return r.finished.catch(function () {}); })).then(function () {
      ghost.remove();
      to.style.transformOrigin = "";
      if (card) card.style.overflow = "";
    });
  }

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

    function close(why) {                               // back to the password, closing into the button
      run++;
      island(null);
      stop(video);
      cam.classList.remove("live", "seen", "done");
      morph(stage, btn, function () {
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
      if (card.classList.contains("faceid-on")) return;
      var me = ++run;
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

      var dipAt = -1e9, lastPrint = 0, printing = false;
      function step() {
        if (me !== run) return;
        if (performance.now() - began > WAIT_MS) {
          fail(blinked ? "Face not recognized. Try again, or " + OTHER + "." : "No blink was seen. Try again, or " + OTHER + ".");
          return;
        }
        quick(video).then(function (r) {
          if (me !== run) return;
          var why = check(r, video), now = performance.now();
          if (r && !why) {
            cam.classList.add("seen");
            // a blink: the eyes dip well below this person's own open level and open again within a moment (relative,
            // so it works for any eyes, glasses and camera; a dip that fell between two looks still counts when the
            // eyes are seen partly closed and then open)
            var e = eyes(r.landmarks.positions);
            base = Math.max(e, base * 0.998);
            if (e < base * BLINK_SHUT) dipAt = now;
            else if (e > base * BLINK_OPEN && now - dipAt < BLINK_MS && !blinked) { blinked = true; lastPrint = 0; }
            say.textContent = blinked ? "Look at the camera" : "Now blink";
            // a face print now and then, facing the camera (and at once after the blink)
            if (!printing && now - lastPrint > 450 && Math.abs(pose(r.landmarks.positions).yaw) < 0.35) {
              printing = true; lastPrint = now;
              Promise.resolve(window.faceapi.detectSingleFace(video, opts(416)).withFaceLandmarks().withFaceDescriptor()).then(function (f) {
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
    if (!ok) { add.disabled = true; msg.textContent = "Face ID needs a camera and a secure address (localhost or https)."; msg.hidden = false; return; }
    function done(text, isError) {
      run++;
      island(null);
      stop(video);
      morph(enrol, add, function () { enrol.hidden = true; actions.hidden = false; cam.classList.remove("live", "seen", "done"); });
      if (text) { msg.textContent = text; msg.hidden = false; msg.classList.toggle("bad", !!isError); }
    }
    cancel.addEventListener("click", function () { done(""); });
    ["pointerenter", "focus", "touchstart"].forEach(function (n) { add.addEventListener(n, early(setup), { once: true, passive: true }); });
    add.addEventListener("click", function () {
      var me = ++run, ring = ticks(cam), lines = ring.children;
      var looks = [], pass = 1, base = null, frames = [], shot = {}, lastShot = 0, passBegan = 0, lit = 0, pause = 0, sm = { x: 0, y: 0 };
      msg.hidden = true;
      say.textContent = "Position your face in the frame";
      cam.classList.add("enrolling");
      var opened = morph(add, enrol, function () { actions.hidden = true; enrol.hidden = false; });
      island("scan", "Face ID");
      var camP = camera(video);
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
        post(setup.getAttribute("data-add"), csrf, { prints: JSON.stringify(looks.slice(0, 24)) }).then(function (j) {
          if (me !== run) return;
          if (!j.ok) { island("fail", "Try Again"); setTimeout(function () { done(j.message || "Face ID couldn't be set up. Try again.", true); }, 900); return; }
          try { localStorage.setItem(KEY, "1"); } catch (e) {}
          cam.classList.add("done"); say.textContent = "Face ID is now set up";
          island("ok", "Face ID Is On");
          stop(video);
          setTimeout(function () { island(null); location.reload(); }, 1300);
        }, function () { done("Face ID couldn't be saved. Check the connection and try again.", true); });
      }
    });
  })();
})();
