/* Liquid Glass dropdowns, made the way the sidebar menu is made.
   - One glass lens sits on the chosen option. It moves with spring physics (speed, weight, a little
     stretch, a little overshoot), exactly like the menu's lens.
   - Hovering does nothing to it. PRESS an option and the lens heads there and lifts; hold and drag with
     the mouse and it follows your pointer along the list; let go and it drops onto the nearest option,
     which is then chosen. Only the main (left) button moves it: a right click leaves it alone.
   - Unlike the sidebar, the lens does not bend the label under it: inside a dropdown list Chrome draws that
     bent copy in the wrong place (shifted and garbled), so here the glass only brightens what is under it.
   - The arrow turns over when the list opens, and the tick springs in on the option the lens is heading for.
   It only runs where the browser lets the list be styled (appearance: base-select); elsewhere the normal list is used. */
(function () {
  "use strict";
  if (!window.CSS || !CSS.supports("appearance", "base-select")) return;
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };


  /* ---- icons for the options, drawn like the sidebar's (24 x 24 grid, 1.75 line), each with its own short move ---- */
  var ICONS = {
    all: '<rect class="i-t1" x="3.5" y="3.5" width="7" height="7" rx="2"/><rect class="i-t2" x="13.5" y="3.5" width="7" height="7" rx="2"/><rect class="i-t3" x="13.5" y="13.5" width="7" height="7" rx="2"/><rect class="i-t4" x="3.5" y="13.5" width="7" height="7" rx="2"/>',
    gauge: '<path d="M4.2 17.5a7.8 7.8 0 1 1 15.6 0"/><path d="M12 7.1v1.4M6.6 10.1l1 1M17.4 10.1l-1 1"/><path class="i-needle" d="M12 17.5l3.4-4.4"/><circle cx="12" cy="17.5" r="1.3" fill="currentColor"/>',
    both: '<path d="M3 17.5a6.6 6.6 0 0 1 13.2 0"/><path class="i-needle" d="M9.6 17.5l2.9-3.7"/><circle cx="9.6" cy="17.5" r="1.2" fill="currentColor"/><path class="i-w1" d="M17.6 9.2a3.4 3.4 0 0 1 0 4.8"/><path class="i-w2" d="M19.9 6.9a6.6 6.6 0 0 1 0 9.4"/>',
    horn: '<path d="M4 10v4a1 1 0 0 0 1 1h2.6l4.4 3.6V5.4L7.6 9H5a1 1 0 0 0-1 1z"/><path class="i-w1" d="M15.4 9.4a3.6 3.6 0 0 1 0 5.2"/><path class="i-w2" d="M17.9 6.9a7.2 7.2 0 0 1 0 10.2"/>',
    flag: '<path d="M5.5 21V3.8"/><path class="i-flag" d="M5.5 4.4h11.2l-2.3 3.8 2.3 3.9H5.5"/>',
    review: '<g class="i-scan"><circle cx="10.5" cy="10.5" r="5.6"/><path d="M14.6 14.6l5 5"/></g>',
    resolved: '<circle cx="12" cy="12" r="8.5"/><path class="i-check" pathLength="1" d="M8.2 12.4l2.6 2.6 5-5.3"/>',
    dismissed: '<circle cx="12" cy="12" r="8.5"/><path class="i-x" d="M9.3 9.3l5.4 5.4M14.7 9.3l-5.4 5.4"/>',
    power: '<path class="i-pw" d="M7.2 7.3a7 7 0 1 0 9.6 0"/><path class="i-pwl" d="M12 3.6v7.2"/>',
    doc: '<path d="M7 3.5h7l4 4v13H7a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/><path d="M14 3.5v4h4"/><path class="i-l1" d="M9 11.5h6"/><path class="i-l2" d="M9 14.5h6"/><path class="i-l3" d="M9 17.5h3.8"/>',
    live: '<circle cx="12" cy="12" r="1.7" fill="currentColor"/><path class="i-r1" d="M8.6 8.6a4.8 4.8 0 0 0 0 6.8M15.4 8.6a4.8 4.8 0 0 1 0 6.8"/><path class="i-r2" d="M5.8 5.8a8.8 8.8 0 0 0 0 12.4M18.2 5.8a8.8 8.8 0 0 1 0 12.4"/>',
    person: '<circle class="i-head" cx="12" cy="8" r="3.7"/><path class="i-body" d="M4.6 20a7.4 7.4 0 0 1 14.8 0"/>',
    personplus: '<circle class="i-head" cx="10" cy="8" r="3.5"/><path class="i-body" d="M3.2 20a6.9 6.9 0 0 1 13.8 0"/><path class="i-plus" d="M19 7v5M16.5 9.5h5"/>',
    car: '<g class="i-drive"><path d="M5.3 11l1.4-4a2.2 2.2 0 0 1 2.1-1.5h6.4A2.2 2.2 0 0 1 17.3 7l1.4 4"/><rect x="3.3" y="11" width="17.4" height="6.2" rx="2.2"/><path d="M6.4 17.2v1.9M17.6 17.2v1.9"/><circle cx="7.4" cy="14.1" r=".6" fill="currentColor"/><circle cx="16.6" cy="14.1" r=".6" fill="currentColor"/></g>',
    moto: '<g class="i-drive"><circle cx="5.8" cy="16" r="3.2"/><circle cx="18.2" cy="16" r="3.2"/><path d="M5.8 16l3.6-5.5h4.4l4.4 5.5"/><path d="M12.6 10.5l-1.4-3H8.8M13.8 10.5l1.6-3h2.4"/></g>',
    truck: '<g class="i-drive"><path d="M3.5 6.5h10.6v10H3.5z"/><path d="M14.1 9.6h3.7l2.7 3.1v3.8h-6.4"/><circle cx="7" cy="17.6" r="1.7"/><circle cx="17" cy="17.6" r="1.7"/></g>',
    letter: '<rect x="3.5" y="6" width="17" height="12.5" rx="2"/><path class="i-lid" d="M4.2 7.2 12 13l7.8-5.8"/>',
    dispute: '<g class="i-shake"><path d="M5 5h14a1.5 1.5 0 0 1 1.5 1.5v8.6A1.5 1.5 0 0 1 19 16.6h-8l-4.6 3.6v-3.6H5a1.5 1.5 0 0 1-1.5-1.5V6.5A1.5 1.5 0 0 1 5 5z"/><path d="M12 8.2v3.8"/><circle cx="12" cy="14.3" r=".6" fill="currentColor"/></g>'
  };
  var MAP = {                                   /* which icon each option gets, by the dropdown's name and the option's value */
    type: { "": "both", speeding: "gauge", honking: "horn" },
    status: { "": "all", flagged: "flag", under_review: "review", resolved: "resolved", dismissed: "dismissed" },
    sms_mode: { off: "power", log: "doc", live: "live" },
    email_mode: { off: "power", log: "doc", live: "letter" },
    vehicle_type: { car: "car", motorcycle: "moto", other: "truck" },
    kind: { apology: "letter", dispute: "dispute" },
    user_id: { "": "personplus", "*": "person" }
  };
  function svg(name) {
    return '<svg class="ico" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.75" ' +
           'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + ICONS[name] + "</svg>";
  }
  /* one ready-made icon per kind, copied into each option (copying is much quicker than building it each time) */
  var made = {};
  function icon(name) {
    if (!made[name]) {
      var span = document.createElement("span");
      span.className = "opt-ico"; span.setAttribute("aria-hidden", "true");
      span.innerHTML = svg(name);
      made[name] = span;
    }
    return made[name].cloneNode(true);
  }
  function addIcons(select) {
    var map = MAP[select.name];
    if (!map) return false;
    var opts = select.options, n = 0, FIRST = 40;
    function fill(upto) {
      for (; n < Math.min(upto, opts.length); n++) {
        var o = opts[n], name = map[o.value] || map["*"];
        if (name && !o.querySelector(".opt-ico")) o.insertBefore(icon(name), o.firstChild);
      }
    }
    /* A long list (every driver, on the Vehicles page) gets its first icons now and the rest in small batches while
       the page is idle, so the page is not held up drawing hundreds of icons nobody has opened yet. Opening the list
       finishes them at once. */
    fill(FIRST);
    if (n < opts.length) {
      var later = window.requestIdleCallback || function (f) { return setTimeout(f, 50); };
      var batch = function () { fill(n + 150); if (n < opts.length) later(batch); };
      later(batch);
      var all = function () { fill(opts.length); };
      select.addEventListener("pointerdown", all, true);
      select.addEventListener("keydown", all, true);
      select.addEventListener("focus", all);
    }
    /* the closed field shows the chosen option's icon too (the browser copies it into <selectedcontent>) */
    var b = document.createElement("button");
    b.type = "button"; b.className = "sel-btn";
    b.appendChild(document.createElement("selectedcontent"));
    select.insertBefore(b, select.firstChild);
    return true;
  }
  /* play an option's move: the same idea as the sidebar (restart it if it is already playing) */
  function play(el) {
    if (!el || calm) return;
    el.classList.remove("ico-play");
    void el.offsetWidth;
    el.classList.add("ico-play");
    clearTimeout(el._icoTimer);
    el._icoTimer = setTimeout(function () { el.classList.remove("ico-play"); }, 1000);
  }

  function setup(select) {
    if (select.multiple || select.classList.contains("has-lens")) return;
    var pill = document.createElement("div"); pill.className = "sel-lens"; pill.setAttribute("aria-hidden", "true");
    var ref = document.createElement("div"); ref.className = "sel-ref"; ref.setAttribute("aria-hidden", "true");
    /* the lens lives in a clipping layer exactly as tall as the options: however it swells or stretches,
       it can never make the list scroll sideways or show a scroll bar */
    var clip = document.createElement("div"); clip.className = "sel-clip"; clip.setAttribute("aria-hidden", "true");
    clip.appendChild(pill);
    select.appendChild(ref); select.appendChild(clip);
    select.classList.add("has-lens");
    if (addIcons(select)) select.classList.add("has-icons");
    /* the options arrive one after another (style.css): only the first few need a place in the queue; the rest share
       the last one (the stylesheet gives them 8), so a long list is not restyled option by option */
    for (var oi = 0; oi < Math.min(8, select.options.length); oi++) select.options[oi].style.setProperty("--i", oi);

    var X = new Spring(0), Y = new Spring(0), SX = new Spring(1), SY = new Spring(1), LIFT = new Spring(0);
    /* the jelly, as on every glass pill: held, it leans toward the pointer sideways and stretches that way, and wobbles
       back when let go; never past the list's edge (ROOM: the list's padding, so the clip never cuts it) */
    var JX = new Spring(0), JS = new Spring(0), ROOM = 5;
    var size = { w: 0, h: 0 }, seat = { x: 0, y: 0 };
    var goal = null, dragging = false, start = null, pressed = null, raf = 0, last = 0;

    /* Where an option sits, from the page layout itself (offsetLeft/offsetTop ignore every transform). The list
       grows open and each option slides in, so on-screen measurements are off while that plays: these are not. */
    function box(opt) {
      var gap = parseFloat(getComputedStyle(opt).borderTopWidth) || 0;     /* options touch; the pill is drawn inside a transparent border */
      var w = opt.offsetWidth, h = opt.offsetHeight;
      return { x: opt.offsetLeft - ref.offsetLeft + w / 2, y: opt.offsetTop - ref.offsetTop + h / 2, w: w, h: h - 2 * gap };
    }
    /* the pointer, in those same layout units (only needed while dragging, when the list is at rest) */
    function pointerY(clientY) {
      var n = ref.getBoundingClientRect(), sy = (n.height / (ref.offsetHeight || n.height)) || 1;
      return (clientY - n.top) / sy;
    }
    function nearest(y) {
      var best = null, bd = 1e9;
      Array.prototype.forEach.call(select.options, function (o) { var d = Math.abs(box(o).y - y); if (d < bd) { bd = d; best = o; } });
      return best;
    }
    function mark(opt) {              /* the tick belongs to the option the lens is heading for */
      Array.prototype.forEach.call(select.options, function (o) { if (o === opt) o.setAttribute("data-goal", ""); else o.removeAttribute("data-goal"); });
    }

    function paint() {
      /* pressing swells it by a few pixels (not a percentage: a wide option would grow past the list's edge) */
      var speed = Math.abs(Y.s), st = Math.min(speed / 1700, .3), fx = 1 - st * .16, fy = 1 + st;
      var upX = 1 + 8 * LIFT.v / (size.w || 1), upY = 1 + 6 * LIFT.v / (size.h || 1);
      var w = size.w || 1, lean = Math.max(-ROOM, Math.min(ROOM, JX.v));
      var sx = SX.v * fx * upX * (1 + JS.v), sy = SY.v * fy * upY * (1 - JS.v * 1.5);
      sx = Math.min(sx, 1 + 2 * (ROOM - Math.abs(lean)) / w);              /* swell + lean stay inside the list */
      pill.style.width = size.w + "px"; pill.style.height = size.h + "px";
      pill.style.transform = "translate(" + (X.v - size.w / 2 + lean) + "px," + (Y.v - size.h / 2) + "px) scale(" +
        Math.max(.3, sx) + "," + Math.max(.3, sy) + ")";
    }
    function aim(opt) {
      var b = box(opt), lw = size.w * SX.v, lh = size.h * SY.v;
      goal = opt; mark(opt);
      size.w = b.w; size.h = b.h;
      if (lw > 0 && lh > 0) { SX.v = lw / b.w; SY.v = lh / b.h; }
      SX.to = 1; SY.to = 1; X.to = b.x; Y.to = b.y; seat = b;
     
    }
    function tick(now) {
      var dt = Math.min(.05, (now - last) / 1000 || .016); last = now;
      var k = dragging ? 520 : 230, c = dragging ? 34 : 21;
      for (var n = Math.max(1, Math.round(dt / .004)), h = dt / n; n--;) {
        X.step(k, c, h); Y.step(k, c, h); SX.step(260, 24, h); SY.step(260, 24, h); LIFT.step(420, 26, h);
        var jk = start ? 520 : 300, jc = start ? 30 : 13;          /* gentle while held, bouncy when let go */
        JX.step(jk, jc, h); JS.step(jk, jc, h);
      }
      paint();
      if (!dragging && !start && X.still(.05) && Y.still(.05) && SX.still(.002) && SY.still(.002) && LIFT.still(.002) && JX.still(.05) && JS.still(.001)) {
        X.v = X.to; Y.v = Y.to; SX.v = SY.v = 1; X.s = Y.s = SX.s = SY.s = 0; LIFT.v = LIFT.to; JX.v = JS.v = JX.s = JS.s = 0; paint(); raf = 0; return;
      }
      raf = requestAnimationFrame(tick);
    }
    function run() {
      if (calm) { X.v = X.to; Y.v = Y.to; SX.v = SY.v = 1; LIFT.v = 0; JX.v = JS.v = 0; paint(); return; }
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
    }

    /* ---- the list opened: sit on the chosen option ---- */
    pill.addEventListener("animationstart", function (e) {
      if (e.animationName !== "sel-lens-open") return;
      select.classList.remove("sel-commit"); clearTimeout(commitTimer);
      dragging = false; start = null; pressed = null; LIFT.to = 0; LIFT.v = 0; JX.v = JX.to = JS.v = JS.to = 0;
      var chosen = select.options[select.selectedIndex] || select.options[0];
      if (!chosen) return;
      var lastOpt = select.options[select.options.length - 1];
      clip.style.height = (lastOpt.offsetTop - ref.offsetTop + lastOpt.offsetHeight + 6) + "px";
      var b = box(chosen); seat = b; goal = chosen; mark(chosen);
      size.w = b.w; size.h = b.h; X.v = X.to = b.x; Y.v = Y.to = b.y; X.s = Y.s = 0;
      SX.v = SY.v = calm ? 1 : .8; SX.to = SY.to = 1;                 /* it settles in with a small swell */
      paint(); run();
    });

    /* ---- press, drag, let go (left button only) ---- */
    function optionOf(e) { return e.target && e.target.closest ? e.target.closest("option") : null; }
    select.addEventListener("pointerdown", function (e) {
      var o = optionOf(e);
      if (!o || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !select.matches(":open")) return;
      pressed = o; start = { x: e.clientX, y: e.clientY, id: e.pointerId, mouse: e.pointerType !== "touch" };
      LIFT.to = calm ? 0 : 1; aim(o); run();
    });
    select.addEventListener("pointermove", function (e) {
      if (!start || e.pointerId !== start.id || !start.mouse) return;
      var dx = e.clientX - start.x;                                   /* the jelly, sideways */
      JX.to = Math.max(-ROOM, Math.min(ROOM, dx * .14)); JS.to = Math.min(Math.abs(dx) / 300, .04); run();
      if (!dragging) {
        if (Math.abs(e.clientX - start.x) + Math.abs(e.clientY - start.y) < 6) return;
        dragging = true;
      }
      var py = pointerY(e.clientY), opts = select.options;
      var first = box(opts[0]), lastB = box(opts[opts.length - 1]), near = nearest(py), nb = box(near);
      if (near !== goal) { goal = near; mark(near); }          /* passing over an option does not play its icon */
      if (nb.w !== size.w || nb.h !== size.h) { var lw = size.w * SX.v, lh = size.h * SY.v; size.w = nb.w; size.h = nb.h; SX.v = lw / nb.w; SY.v = lh / nb.h; }
      Y.to = Math.min(Math.max(py, first.y), lastB.y); X.to = first.x;
      run();
    });
    /* The browser chooses the option under the pointer when the button comes up, and closes the list after a
       short moment (the CSS keeps it on screen long enough to see the lens land). Here the lens drops onto
       the option it is over; if the button came up between options and nothing was chosen, it goes back. */
    function release(e) {
      if (!start || (e && e.pointerId !== start.id)) return;
      var wasDrag = dragging; dragging = false; start = null; LIFT.to = 0; JX.to = 0; JS.to = 0;
      var target = e && e.type === "pointerup" ? (wasDrag ? nearest(Y.v) : pressed) : null;
      if (target) committing();                            // the list stays up until the icon has finished its move
      pressed = null;
      if (target) { aim(target); run(); play(target); return; }   /* only the option you choose plays its icon */
      aim(select.options[select.selectedIndex] || select.options[0]); run();
    }
    select.addEventListener("pointerup", release);
    select.addEventListener("change", function () { setTimeout(function () { play(select.querySelector(".sel-btn")); }, 60); });
    select.addEventListener("pointercancel", release);

    var commitTimer = 0;
    function committing() {
      select.classList.add("sel-commit");
      clearTimeout(commitTimer);
      commitTimer = setTimeout(function () { select.classList.remove("sel-commit"); }, 1400);
    }
    select.addEventListener("keydown", function (e) {
      if ((e.key === "Enter" || e.key === " ") && select.matches(":open")) { committing(); if (goal) play(goal); }
    });

    /* The list's scroll bar, the Apple way: none at all when every option fits (the browser could show one for a
       pixel or two of rounding on a scaled screen, some times and not others), and a thin grey capsule with no
       arrows when the list really is longer than the room it has (style.css: sel-scrolls). Measured each time it
       opens; the answer is kept for the next time, so it is right from the first frame. */
    function fitCheck() {
      requestAnimationFrame(function () {
        if (!select.matches(":open")) return;
        var opts = select.querySelectorAll("option");
        if (!opts.length) return;
        var first = opts[0].getBoundingClientRect(), last = opts[opts.length - 1].getBoundingClientRect();
        var rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
        var room = Math.min(26 * rem, innerHeight / 2 - 2.5 * rem) - 14;     // the list's height limit, less its padding
        select.classList.toggle("sel-scrolls", last.bottom - first.top > room + 2);
      });
    }
    select.addEventListener("pointerdown", fitCheck);
    select.addEventListener("keydown", fitCheck);

    /* keyboard: the lens follows the option the arrow keys are on */
    select.addEventListener("keydown", function () {
      requestAnimationFrame(function () {
        if (!select.matches(":open")) return;
        var o = select.querySelector("option:focus, option:focus-visible");
        if (o && o !== goal) { aim(o); run(); }
      });
    });
    window.addEventListener("pointerup", function (e) {
      if (start && e.pointerId === start.id && !select.contains(e.target)) release({ pointerId: e.pointerId, type: "pointercancel" });
    });

    /* The field stretches like jelly when it is pressed and pulled (glass.js), and the browser would place and size
       the open list from the stretched field, so the list grew, shrank and slid with it. So the list is placed from
       an invisible marker kept exactly where the field sits at rest (style.css: position-anchor), and the field can
       wobble on its own. The marker follows the field while it is pressed or open (scrolling, resizing). */
    var marker = document.createElement("span"), mark2 = "--sel-rest-" + (++anchors);
    marker.className = "sel-anchor"; marker.setAttribute("aria-hidden", "true");
    marker.style.setProperty("anchor-name", mark2);
    document.body.appendChild(marker);
    select.style.setProperty("--sel-anchor", mark2);
    var follow = 0;
    function seatMarker() {
      var r = window.rsRestRect ? window.rsRestRect(select) : select.getBoundingClientRect();
      marker.style.left = r.left + "px"; marker.style.top = r.top + "px";
      marker.style.width = r.width + "px"; marker.style.height = r.height + "px";
    }
    function busy() { var p = select._press; return select.matches(":open") || !!(p && (p.held || p.raf)); }
    function keep() { seatMarker(); follow = busy() ? requestAnimationFrame(keep) : 0; }
    function watch() { seatMarker(); if (!follow) follow = requestAnimationFrame(keep); }
    select.addEventListener("pointerdown", watch, true);
    select.addEventListener("keydown", watch, true);
    select.addEventListener("focus", watch);
    seatMarker();
  }

  /* A click anywhere else closes an open list. The browser does that itself, but a list could stay open until an
     option was chosen (seen in Chrome on Windows). So if a list is still open a moment after a click outside it, it
     is closed here: its look is switched back to the browser's own for one frame (style.css: sel-shut), the one
     way a page can close it; the field itself does not change. */
  var outside = [];
  function shut(select) {
    select.classList.add("sel-shut");
    void select.offsetWidth;
    try { getComputedStyle(select, "::picker(select)").getPropertyValue("appearance"); } catch (e) {}
    requestAnimationFrame(function () { select.classList.remove("sel-shut"); });
  }
  document.addEventListener("pointerdown", function (e) {
    outside = Array.prototype.filter.call(document.querySelectorAll("select.has-lens"), function (sel) {
      return sel.matches(":open") && !(e.target && sel.contains(e.target));
    });
  }, true);
  document.addEventListener("pointerup", function () {
    var these = outside; outside = [];
    if (these.length) setTimeout(function () { these.forEach(function (sel) { if (sel.matches(":open")) shut(sel); }); }, 160);
  }, true);

  var anchors = 0;
  function init() { Array.prototype.forEach.call(document.querySelectorAll("select"), setup); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
