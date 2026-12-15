/* Notifications at the top of the window, as on an iPhone (templates/_flash.html).
   - A message from the page ("Account saved.") drops in as a glass banner on a spring, waits, and rises away.
   - While you are signed in, the page hears at once when the detector records a new violation (a stream from
     alerts.py; where that cannot be kept, it asks every few seconds). A banner then drops in over whatever page is open: the RoadSense tile, what was seen and when,
     the plate and the reading. Click it to open that record.
   - Point at a banner to keep it; drag it up (or press x) to put it away; pulled down, it gives a little and springs
     back.
   - Several at once group as on an iPhone: the newest in front with "3 more notifications" written in it, the older
     ones tucked in behind it as plates of the same height, each a little smaller. Click (or tap) the group and it
     opens into a list, with "Show Less" and a clear button (x, "Clear All") at its top right, the way a group opens
     in Notification Center; it scrolls when it is long. None
     is dropped when many arrive at once, nothing times out while the list is open, and each new one keeps the group
     up a little longer, so an older one never vanishes while it is being read. Each banner sits in a holder (.bwrap)
     that does the stacking, so the banner's own drop, drag and press never fight with it. */
(function () {
  "use strict";
  var stack = document.getElementById("banners");
  if (!stack) return;
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  var KEEP = 20, MAX = 4, PEEK = 10, GAP = 8, HEAD = 40, open = false, pinned = false, closeTimer = 0;   // MAX: more new alerts than this at once come as one "N new violations"
  // the open group's controls, at its top right as in Notification Center: "Show Less", and x, which reads
  // "Clear All" when pointed at
  var bar = document.createElement("div");
  bar.className = "banners-bar";
  bar.innerHTML = '<button type="button" class="btn btn-sm bb-more">Show Less</button>' +
    '<button type="button" class="btn btn-sm bb-clear" aria-label="Clear All"><svg viewBox="0 0 24 24" width="12" height="12" fill="none" ' +
    'stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg><span>Clear All</span></button>';
  stack.appendChild(bar);
  var moreBtn = bar.querySelector(".bb-more"), clearBtn = bar.querySelector(".bb-clear");
  moreBtn.addEventListener("click", function () { pinned = false; open = false; resume(); layout(); });
  clearBtn.addEventListener("click", function () { pinned = false; open = false; live().forEach(function (w) { dismiss(w.firstElementChild); }); });
  // a click (or tap) on a tucked-in group opens it, as on an iPhone, instead of opening the front one; then each
  // one can be read, opened or put away
  stack.addEventListener("click", function (e) {
    if (open || live().length < 2) return;
    var w = e.target.closest && e.target.closest(".bwrap"), b = w && w.firstElementChild;
    if (!w || w._gone || !b || b._moved || e.target.closest(".banner-close")) return;
    e.preventDefault(); e.stopImmediatePropagation();
    pinned = true; fan(true);
  }, true);
  // "3 more notifications", written in the front one while the group is tucked in
  function count(b, n) {
    if (!b) return;
    var c = b.querySelector(".banner-count");
    if (!n) { if (c) c.remove(); return; }
    if (!c) {
      c = document.createElement("span"); c.className = "banner-count";
      (b.querySelector(".banner-body") || b).appendChild(c);
    }
    c.textContent = n + (n === 1 ? " more notification" : " more notifications");
  }
  function pauseAll() { live().forEach(function (w) { var b = w.firstElementChild; if (b && b._pause) b._pause(); }); }
  function resume() { live().forEach(function (w) { var b = w.firstElementChild; if (b && b._run && !b._held) b._run(); }); }

  // ---- the stack: where each holder sits (tucked in, or fanned out while pointed at) ----
  function live() { return Array.prototype.filter.call(stack.children, function (w) { return w.classList.contains("bwrap") && !w._gone; }); }
  function layout() {
    var ws = live(), many = ws.length > 1, spread = open && many, y = spread ? HEAD : 0;
    stack.classList.toggle("open", spread);
    stack.classList.toggle("stacked", many && !open);
    // depths first: the plates behind take the front one's height, and the front one says how many are behind it
    ws.forEach(function (w, i) {
      w.setAttribute("data-depth", open ? "0" : String(Math.min(i, 3)));
      count(w.firstElementChild, !open && many && i === 0 ? ws.length - 1 : 0);
    });
    var first = ws[0] && ws[0].firstElementChild ? ws[0].firstElementChild.offsetHeight : 0;
    stack.style.setProperty("--front-h", first + "px");
    ws.forEach(function (w, i) {
      var h = w.firstElementChild ? w.firstElementChild.offsetHeight : 0;
      if (open) { w.style.translate = "0 " + y + "px"; w.style.scale = "1"; w.style.opacity = "1"; y += h + GAP; }
      else {
        w.style.translate = "0 " + (Math.min(i, 2) * PEEK) + "px";
        w.style.scale = String(1 - 0.05 * Math.min(i, 2));
        w.style.opacity = i > 2 ? "0" : "1";
      }
      w.style.zIndex = String(50 - i);
    });
    var h = open ? Math.max(0, y - GAP) : first + Math.min(ws.length - 1, 2) * PEEK;
    stack.style.height = h + "px";
    // the open group's controls, over it at the top right
    bar.classList.toggle("on", spread);
    // The open list scrolls only when it is taller than the window. A scrolling box frosts its whole rectangle behind
    // the glass banners in Chrome (a pale box with square corners around the list), so it is not one unless it must be.
    var room = window.innerHeight - stack.getBoundingClientRect().top - 56;
    stack.classList.toggle("scroll", spread && h > room);
    if (!many && open) { open = false; pinned = false; stack.classList.remove("open"); resume(); layout(); return; }
    melt();
  }
  // ---- glass that melts (liquid.js): fanning out, each plate pulls away from the one above it on a neck of the same
  // glass, which thins and breaks as they settle; folding back, the necks form again as they close in ----
  var necks = window.RSLiquid && !calm ? window.RSLiquid.layer("lq-banner", stack) : null, meltUntil = 0, meltRaf = 0;
  function melt() {
    if (!necks) return;
    meltUntil = performance.now() + 950;
    if (!meltRaf) meltRaf = requestAnimationFrame(meltStep);
  }
  function meltStep(now) {
    meltRaf = 0;
    var left = meltUntil - now;
    if (left <= 0) { necks.hide(); return; }
    var fade = Math.min(1, left / 280), base = stack.getBoundingClientRect(), rects = [];
    live().forEach(function (w) {
      var b = w.firstElementChild;
      if (!b || w.style.opacity === "0") return;
      var r = b.getBoundingClientRect();
      rects.push({ left: r.left - base.left, top: r.top - base.top + stack.scrollTop, right: r.right - base.left, bottom: r.bottom - base.top + stack.scrollTop });
    });
    rects.sort(function (p, q) { return p.top - q.top; });
    var items = [];
    for (var i = 1; i < rects.length; i++) {
      var gap = rects[i].top - rects[i - 1].bottom;
      if (gap > 0) items.push({ a: rects[i - 1], b: rects[i], k: Math.max(0, Math.min(1, 1 - gap / 22)) * fade });
    }
    necks.draw(items);
    meltRaf = requestAnimationFrame(meltStep);
  }
  // a click anywhere else closes an opened group, as tapping away does on an iPhone
  document.addEventListener("pointerdown", function (e) {
    if (pinned && !stack.contains(e.target)) { pinned = false; open = false; resume(); layout(); }
  }, true);
  function fan(on) {
    clearTimeout(closeTimer);
    if (on === open) return;
    if (on) { open = true; pauseAll(); layout(); }
    else if (!pinned) closeTimer = setTimeout(function () { open = false; resume(); layout(); }, 260);
  }
  function wrap(b) {
    var w = document.createElement("div");
    w.className = "bwrap";
    b.parentNode ? b.parentNode.insertBefore(w, b) : stack.insertBefore(w, stack.firstChild);
    w.appendChild(b);
    return w;
  }

  function dismiss(b) {
    if (b._gone) return;
    b._gone = true; clearTimeout(b._timer);
    var w = b.parentNode && b.parentNode.classList.contains("bwrap") ? b.parentNode : null;
    if (w) w._gone = true;
    b.classList.add("banner-out");
    setTimeout(function () { (w || b).remove(); if (live().length < 2) open = false; layout(); }, calm ? 0 : 360);
  }

  function arm(b) {
    // a banner carried over from the last page goes on with the time it had left (data-until), not a fresh one
    var until = +b.getAttribute("data-until") || 0;
    var stay = until ? until - Date.now() : (parseFloat(b.getAttribute("data-stay")) || 6) * 1000, started = 0, held = false;
    function run() { if (b._gone || open) return; started = Date.now(); clearTimeout(b._timer); b._timer = setTimeout(function () { dismiss(b); }, Math.max(1200, stay)); }
    function pause() { if (b._gone || !b._timer) return; clearTimeout(b._timer); b._timer = 0; stay -= Date.now() - started; }
    b._left = function () { return b._timer ? Math.max(1200, stay) - (Date.now() - started) : stay; };   // ms still to show
    b._run = run; b._pause = pause;
    b._stay = stay;
    b._extend = function (ms) { stay = Math.max(stay, ms); };
    b.addEventListener("pointerenter", function (e) { if (e.pointerType === "mouse") { held = true; pause(); } });
    b.addEventListener("pointerleave", function (e) { if (e.pointerType === "mouse" && held && !drag) { held = false; run(); } });
    var close = b.querySelector(".banner-close");
    if (close) close.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); dismiss(b); });

    // drag up to put it away (down: it gives a little, like rubber). A live alert is a link, and the browser would
    // pick a link up to drop it elsewhere (and stop the drag here), so it is not draggable that way.
    if (b.tagName === "A") b.setAttribute("draggable", "false");
    var drag = null, moved = false;
    b.addEventListener("pointerdown", function (e) {
      if (e.button || (close && close.contains(e.target))) return;
      drag = { y: e.clientY, t: performance.now(), id: e.pointerId, dy: 0 }; moved = false;
      b.style.transition = "none";
    });
    b.addEventListener("pointermove", function (e) {
      if (!drag || e.pointerId !== drag.id) return;
      var dy = e.clientY - drag.y;
      if (!moved && Math.abs(dy) < 5) return;
      if (!moved) { moved = true; b._moved = true; b._held = true; if (b._glide) b._glide.cancel(); try { b.setPointerCapture(e.pointerId); } catch (err) {} pause(); }
      drag.dy = dy;
      b.style.translate = "0 " + (dy < 0 ? dy : Math.pow(dy, .7)).toFixed(1) + "px";
    });
    function release(e) {
      if (!drag || (e && e.pointerId !== drag.id)) return;
      var d = drag; drag = null; b._held = false;
      if (!moved) return;
      setTimeout(function () { b._moved = false; }, 0);   // the click that ends this drag still sees it, the next one not
      var speed = d.dy / Math.max(1, performance.now() - d.t);       // px per ms; negative is up
      b.style.transition = "translate .5s cubic-bezier(.2, 1.25, .3, 1)";
      if (d.dy < -28 || speed < -0.5) { b.style.translate = "0 -140%"; b.style.opacity = "0"; b.style.transition += ", opacity .3s"; dismiss(b); }
      else { b.style.translate = "0 0"; if (!held) run(); }
    }
    b.addEventListener("pointerup", release);
    b.addEventListener("pointercancel", release);
    b.addEventListener("click", function (e) { if (moved) { e.preventDefault(); e.stopImmediatePropagation(); moved = false; } b._moved = false; }, true);
    // opened (a live alert is a link to its record): it has done its job, and is not carried to the record's page
    b.addEventListener("click", function () { if (b.tagName === "A" && !b._moved) b._opened = true; });
    run();
  }

  function add(b) {
    var w = document.createElement("div");
    stack.insertBefore(w, stack.firstChild);                          // the newest in front; the rest tuck in behind
    w.parentNode.replaceChild(b, w); wrap(b);
    layout();
    arm(b);
    // a live alert's RoadSense tile plays its move as the banner lands
    var app = b.querySelector(".banner-app");
    if (app && !calm) {                     // from the start, so the tile never shows whole and then blinks
      app.classList.add("brand-play");
      setTimeout(function () { app.classList.remove("brand-play"); }, 1500);
    }
    // a new one keeps the group up: the others wait at least as long as it does (none is dropped; past KEEP, the
    // oldest go)
    var shown = live();
    for (var i = 1; i < shown.length; i++) {
      var o = shown[i].firstElementChild;
      if (i >= KEEP) { dismiss(o); continue; }
      if (o && o._pause && !o._held && !open) { o._pause(); o._extend(b._stay || 6000); o._run(); }
    }
  }
  // the page's own messages come already in their holders (_flash.html): a banner moved into one after it has
  // started to drop in would start over, and seem to arrive twice
  Array.prototype.forEach.call(stack.querySelectorAll(".banner"), function (b) {
    if (!(b.parentNode && b.parentNode.classList.contains("bwrap"))) wrap(b);
    arm(b);
  });
  layout();
  window.addEventListener("resize", layout);
  window.rsBanner = add;

  // ---- kept across pages, as on an iPhone: a notification stays its time whatever is opened meanwhile ----
  // As a page is left, the banners still showing are written down with the moment each is due to go; the next page
  // puts them back in place before it is first drawn (_flash.html) and they go on counting down from there.
  var KEPT = "roadsense-banners-kept", kept = false;
  function keep() {
    if (kept) return;
    kept = true;
    try {
      var now = Date.now(), out = [];
      live().forEach(function (w) {
        var b = w.firstElementChild;
        if (!b || b._gone || b._opened || !b._left) return;
        var left = b._left();
        if (left < 800) return;
        var c = b.cloneNode(true);
        c.classList.remove("banner-out", "banner-kept", "banner-in");
        c.removeAttribute("style"); c.removeAttribute("data-until");
        Array.prototype.forEach.call(c.querySelectorAll(".banner-count"), function (n) { n.remove(); });
        Array.prototype.forEach.call(c.querySelectorAll(".brand-play"), function (n) { n.classList.remove("brand-play"); });
        out.push({ html: c.outerHTML, until: now + left });
      });
      if (out.length) sessionStorage.setItem(KEPT, JSON.stringify(out)); else sessionStorage.removeItem(KEPT);
    } catch (err) {}
  }
  window.addEventListener("pageswap", keep);        // (before the page is left: with or without its transition)
  window.addEventListener("pagehide", keep);
  window.addEventListener("pageshow", function (e) { if (e.persisted) kept = false; });   // back again from the cache

  // ---- live alerts ----
  var shell = document.querySelector(".shell[data-alerts]"), tpl = document.getElementById("banner-alert");
  if (!shell || !tpl || !window.fetch) return;
  var url = shell.getAttribute("data-alerts"), KEY = "roadsense-alerts", last = +shell.getAttribute("data-alerts-last") || 0;
  try {
    // carry on from the last page in this tab, so a violation recorded while a page was opening is not missed;
    // after a long break, start from now instead of showing old news
    var saved = JSON.parse(sessionStorage.getItem(KEY) || "null");
    if (saved && Date.now() - saved.t < 10 * 60 * 1000 && saved.last <= last) last = saved.last;
  } catch (err) {}
  function save() { try { sessionStorage.setItem(KEY, JSON.stringify({ last: last, t: Date.now() })); } catch (err) {} }
  save();

  function when(s) {
    if (s == null || s < 60) return "now";
    if (s < 3600) return Math.round(s / 60) + "m ago";
    return Math.round(s / 3600) + "h ago";
  }
  function banner(title, text, href, ago, kind) {
    var b = tpl.content.firstElementChild.cloneNode(true);
    b.querySelector(".banner-title").textContent = title;
    b.querySelector(".banner-text").textContent = text;
    b.querySelector(".banner-time").textContent = when(ago);
    b.setAttribute("href", href);
    b.setAttribute("data-stay", "7");
    if (kind) b.classList.add("banner-" + kind);
    add(b);
  }
  function show(d) {
    if (!d) return;
    var items = d.items || [];
    // (the Dynamic Island, if it is up, puts out a second bubble for it: island.js)
    if (items.length || d.more) try { document.dispatchEvent(new CustomEvent("rs-new-violation", { detail: { count: items.length + (d.more || 0) } })); } catch (e) {}
    if (items.length + (d.more || 0) > MAX) {
      var n = items.length + (d.more || 0), top = items[items.length - 1];
      banner(n + " new violations", "Latest: " + top.title.toLowerCase() + " · " + top.text, d.list_url, top.ago, "many");
    } else {
      items.forEach(function (it) { banner(it.title, it.text, it.url, it.ago, it.kind); });
    }
    if (typeof d.last === "number" && d.last >= last) { last = d.last; save(); }
  }

  // At once: a stream the server writes to the moment the detector saves a record (alerts.py). It is closed while
  // the tab is hidden (so a pile of background tabs never ties up the server) and opened again when it is shown.
  var es = null, busy = false, timer = 0, stopped = false;
  function listen() {
    if (stopped || es || !window.EventSource || document.visibilityState === "hidden") return false;
    es = new EventSource(url.replace(/poll$/, "stream") + "?after=" + last);
    es.onmessage = function (e) { try { show(JSON.parse(e.data)); } catch (err) {} };
    es.onerror = function () {
      if (es && es.readyState === EventSource.CLOSED) {      // refused (signed out, or the server is busy): ask instead
        es = null;
        poll();
      }                                                       // otherwise the browser reconnects by itself
    };
    return true;
  }
  function hush() { if (es) { es.close(); es = null; } clearTimeout(timer); }

  // Every few seconds, where a stream cannot be kept (an old browser, or a server with few threads)
  function poll() {
    clearTimeout(timer);
    if (busy || stopped || es || document.visibilityState === "hidden") return;
    busy = true;
    fetch(url + "?after=" + last, { credentials: "same-origin", headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) {
        if (r.status === 401 || r.status === 403) { stopped = true; return null; }   // signed out (in another tab): stop asking
        return r.ok && /json/.test(r.headers.get("content-type") || "") ? r.json() : null;
      })
      .then(show)
      .catch(function () {})
      .then(function () { busy = false; if (!stopped && !es) timer = setTimeout(poll, 5000); });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") { hush(); return; }
    if (!listen()) poll();
  });
  window.addEventListener("pagehide", hush);
  window.addEventListener("pageswap", hush);                 // let go before the page is left (before any morph)
  window.addEventListener("beforeunload", hush);
  if (!listen()) timer = setTimeout(poll, 1500);
})();
