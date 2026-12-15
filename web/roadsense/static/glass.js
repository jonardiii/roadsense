/* Glass controls: read what is behind each button and give it a light or dark tone, so its fill and
   label keep their contrast; move the highlight on a button's rim to where the pointer is. */
(function () {
  "use strict";
  var SELECTOR = ".btn, button.zoombtn, select";
  var BUTTONS = ".btn, button.zoombtn, a.rec";

  function luminance(css) {
    var m = css.match(/[\d.]+/g);
    if (!m || m.length < 3) return null;
    if (m.length > 3 && parseFloat(m[3]) < 0.55) return null;       // see-through: look further back
    var v = m.slice(0, 3).map(function (x) {
      x = x / 255;
      return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
  }

  function toneBehind(el) {
    var r = el.getBoundingClientRect();
    if (!r.width || r.bottom < 0 || r.top > window.innerHeight) return null;
    var stack = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    for (var i = 0; i < stack.length; i++) {
      var n = stack[i];
      if (el.contains(n)) continue;
      if (/^(IMG|VIDEO|CANVAS)$/.test(n.tagName)) return "dark";   // a picture or the live feed
      var l = luminance(getComputedStyle(n).backgroundColor);
      if (l !== null) return l < 0.4 ? "dark" : "light";
    }
    return "light";                                                  // the page itself is white
  }

  // Only the controls on screen (and just off it) are read: a long list has hundreds of buttons, and reading what is
  // behind each one on every frame of a scroll made scrolling heavy. A control coming into view is read as it does.
  var queued = false, onScreen = null, toneIO = null;
  if ("IntersectionObserver" in window && "Set" in window) {
    onScreen = new Set();
    toneIO = new IntersectionObserver(function (entries) {
      var came = false;
      entries.forEach(function (en) {
        if (en.isIntersecting) { onScreen.add(en.target); came = true; } else onScreen.delete(en.target);
      });
      if (came) retoneSoon();
    }, { rootMargin: "160px 0px" });
  }
  function watchTones(root) {
    if (!toneIO || !root || root.nodeType !== 1) return;
    var list = root.matches(SELECTOR) ? [root] : [];
    list = list.concat(Array.prototype.slice.call(root.querySelectorAll(SELECTOR)));
    for (var i = 0; i < list.length; i++) if (!list[i]._toned) { list[i]._toned = true; toneIO.observe(list[i]); }
  }
  function retone() {
    queued = false;
    var els = onScreen ? Array.from(onScreen) : document.querySelectorAll(SELECTOR);
    for (var i = 0; i < els.length; i++) {
      if (!els[i].isConnected) { if (onScreen) onScreen.delete(els[i]); continue; }
      var t = toneBehind(els[i]);
      if (t && els[i].getAttribute("data-tone") !== t) els[i].setAttribute("data-tone", t);
    }
  }
  function queue() { if (!queued) { queued = true; window.requestAnimationFrame(retone); } }
  var retoneSoon = queue;           // (the name "queue" is taken again further down, for the refraction maps)
  function startTones() {
    if (!toneIO) return;
    watchTones(document.body);
    new MutationObserver(function (records) {
      records.forEach(function (r) { for (var i = 0; i < r.addedNodes.length; i++) watchTones(r.addedNodes[i]); });
    }).observe(document.body, { childList: true, subtree: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", startTones); else startTones();

  // Light or dark was switched without reloading: every tone read before is stale (a button that sat on a dark panel
  // now sits on a light one). Forget them all and read again once the new colours are drawn, and once more when the
  // panels' colour transitions have settled. A button off the screen keeps no tone, so it takes its plain look for
  // the new appearance and is read again when it scrolls into view.
  var themeTimers = [];
  document.addEventListener("rs-theme", function () {
    themeTimers.forEach(clearTimeout);
    var els = document.querySelectorAll(SELECTOR);
    for (var i = 0; i < els.length; i++) els[i].removeAttribute("data-tone");
    window.requestAnimationFrame(function () { window.requestAnimationFrame(retone); });
    themeTimers = [setTimeout(retone, 350), setTimeout(retone, 800)];
  });

  window.addEventListener("scroll", queue, { passive: true });
  window.addEventListener("resize", queue);
  window.addEventListener("load", queue);
  document.addEventListener("DOMContentLoaded", queue);

  // A press sends a wave of light out from the point of contact: on every button, the sidebar's tabs and the
  // appearance choices alike. A tab or a choice does not clip what is inside it (a tab's icon drives off past its
  // edge), so its wave gets a clipping layer of the same rounded shape: the light never spills onto the glass around.
  var RIPPLE = BUTTONS + ", .side nav a, .appearance button, .camview button";
  document.addEventListener("pointerdown", function (e) {
    var b = e.target.closest ? e.target.closest(RIPPLE) : null;
    if (!b || e.button || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var r = b.getBoundingClientRect();
    var w = document.createElement("i");
    w.className = "wave";
    w.style.setProperty("--wx", (e.clientX - r.left) + "px");
    w.style.setProperty("--wy", (e.clientY - r.top) + "px");
    var host = b;
    if (!b.matches(BUTTONS)) {
      host = document.createElement("i");
      host.className = "wave-clip";
      host.setAttribute("aria-hidden", "true");
      b.appendChild(host);
    }
    // (never part of the button's layout, whatever the button: in a record's pill it once sat as one more item and
    // pushed the row's other columns aside; and gone even if no animation plays on it, or it would stay there)
    w.style.position = "absolute";
    host.appendChild(w);
    var gone = function () { (host === b ? w : host).remove(); };
    w.addEventListener("animationend", gone);
    setTimeout(gone, 1200);
  }, { passive: true });

  // Receding chrome: scrolling down tucks the bar away, scrolling up brings it back.
  var lastY = window.scrollY || 0, away = false;
  function chrome() {
    var y = Math.max(0, window.scrollY || 0), d = y - lastY;
    if (Math.abs(d) < 6) return;
    var next = d > 0 && y > 90;
    if (next !== away) {
      away = next;
      document.documentElement.setAttribute("data-chrome", away ? "away" : "shown");
    }
    lastY = y;
  }
  window.addEventListener("scroll", chrome, { passive: true });

  // Menu icons: the icon of the item you press plays a short move that matches it (a car drives off, bars
  // grow, a loop turns). The page then changes, so the same move plays on the new page's current item.
  var ICON_KEY = "roadsense-nav-icon", calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function playIcon(a) {
    if (!a || calm) return;
    a.classList.remove("ico-play");
    void a.offsetWidth;                                   // restart the animation if it is already running
    a.classList.add("ico-play");
    clearTimeout(a._icoTimer);
    a._icoTimer = setTimeout(function () { a.classList.remove("ico-play"); }, 1000);
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest(".side nav a, .side-foot .who-pill") : null;
    if (!a || e.button) return;
    playIcon(a);
    try { sessionStorage.setItem(ICON_KEY, String(Date.now())); } catch (err) {}
  }, true);
  // the app icon on a sign-in sheet: not a link, so a click only plays the move, right there (nothing reloads)
  document.addEventListener("click", function (e) {
    var icon = e.target.closest ? e.target.closest(".auth-icon") : null;
    if (icon && !e.button) playBrand(icon);
  });
  document.addEventListener("DOMContentLoaded", function () {
    var stamp = 0;
    try { stamp = +sessionStorage.getItem(ICON_KEY) || 0; sessionStorage.removeItem(ICON_KEY); } catch (err) {}
    if (stamp && Date.now() - stamp < 5000) {
      var cur = document.querySelector('.side nav a[aria-current="page"], .side-foot .who-pill[aria-current="page"]');
      setTimeout(function () { playIcon(cur); }, 140);
    }
  });

  // A button with the trash can (or Export's arrow): pressing it lifts the lid (drops the arrow into the tray) (pointing at it does nothing, as on Apple's). The row's
  // record is not touched until the question that follows is answered.
  function trashOf(e) { var b = e.target.closest ? e.target.closest(".btn") : null; return b && b.querySelector(".trash, .dl") ? b : null; }
  // A delete that asks first (its form has data-confirm): the lid opens on press and stays open while the question is
  // asked; confirm.js closes it again on Cancel. If the press comes to nothing (the pointer slid off), it closes here.
  function asks(b) { return b.form && b.form.hasAttribute("data-confirm") && b.type === "submit" && b.querySelector(".trash"); }
  document.addEventListener("pointerdown", function (e) {
    var b = trashOf(e);
    if (!b || e.button) return;
    if (!asks(b) || calm) { playIcon(b); return; }
    b.classList.add("lid-open");
    var up = function () {
      document.removeEventListener("pointerup", up, true); document.removeEventListener("pointercancel", up, true);
      setTimeout(function () { if (!b._asking) b.classList.remove("lid-open"); }, 250);
    };
    document.addEventListener("pointerup", up, true); document.addEventListener("pointercancel", up, true);
  }, true);
  document.addEventListener("click", function (e) { var b = trashOf(e); if (b && e.detail === 0 && !asks(b)) playIcon(b); }, true);  // Enter or Space

  // The logo: clicking it plays its move (tile springs, lane marks run in, waves ping, letters ripple) once, on the
  // logo of the page that opens (the click itself only squishes the glass). Playing it at the click as well made it
  // run twice: cut off by the page changing, then again on the new page (on the home page, its own reload).
  var BRAND_KEY = "roadsense-brand";
  function playBrand(el) {
    if (!el || calm) return;
    el.classList.remove("brand-play");
    void el.offsetWidth;
    el.classList.add("brand-play");
    clearTimeout(el._brandTimer);
    el._brandTimer = setTimeout(function () { el.classList.remove("brand-play"); }, 1500);
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest(".brand") : null;
    if (!a || e.button) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.defaultPrevented) { playBrand(a); return; }   // (a new tab: this page stays)
    try { sessionStorage.setItem(BRAND_KEY, String(Date.now())); } catch (err) { playBrand(a); }
  }, true);
  document.addEventListener("DOMContentLoaded", function () {
    var stamp = 0;
    try { stamp = +sessionStorage.getItem(BRAND_KEY) || 0; sessionStorage.removeItem(BRAND_KEY); } catch (err) {}
    if (stamp && Date.now() - stamp < 5000) setTimeout(function () { playBrand(document.querySelector(".brand")); }, 140);
  });

  // Press springs, like the sidebar's lens: pressing a glass control swells it a little; dragging while you hold
  // pulls it toward the pointer like something elastic; letting go springs it back with a small overshoot.
  // (Real spring physics, not a fixed animation, so a quick tap and a long press each feel right.)
  // Dropdowns and date fields too: their lists are placed from the field's resting place (rsRestRect below; for a
  // dropdown, select.js keeps a marker there for its list to hang from), so the list never stretches or slides with
  // the field. The sidebar's pill has its own version (app.html).
  var PRESS = ".btn, button.zoombtn, a.rec, .gbar > .gbtn, .gbig, .cal-nav, .cal-btn-text, .cal-wrap, select.has-lens, #zv .zgroup, #zv .zclose, .gbar > .gseg, #rs-island:not(.isl-big)";   // (opened, the island holds still: its scrubber and buttons are what move)
  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };
  function pressState(el) {
    if (!el._press) {
      el._press = { sx: new Spring(1), sy: new Spring(1), tx: new Spring(0), ty: new Spring(0), held: false, raf: 0, last: 0,
                    move: getComputedStyle(el).translate === "none" };  // leave elements that are placed with translate alone
    }
    return el._press;
  }
  function pressRun(el) {
    var p = el._press;
    if (p.raf) return;
    p.last = performance.now();
    var tick = function (now) {
      var dt = Math.min(0.05, (now - p.last) / 1000 || 0.016); p.last = now;
      var k = p.held ? 520 : 300, c = p.held ? 30 : 13;            // gentle while held, bouncy on release
      for (var n = Math.max(1, Math.round(dt / 0.004)), h = dt / n; n--;) { p.sx.step(k, c, h); p.sy.step(k, c, h); p.tx.step(k, c, h); p.ty.step(k, c, h); }
      el.style.scale = p.sx.v.toFixed(4) + " " + p.sy.v.toFixed(4);
      if (p.move) el.style.translate = p.tx.v.toFixed(2) + "px " + p.ty.v.toFixed(2) + "px";
      if (!p.held && p.sx.still(0.0015) && p.sy.still(0.0015) && p.tx.still(0.05) && p.ty.still(0.05)) {
        el.style.removeProperty("scale"); if (p.move) el.style.removeProperty("translate");
        p.raf = 0; return;
      }
      p.raf = requestAnimationFrame(tick);
    };
    p.raf = requestAnimationFrame(tick);
  }
  // A dropdown field can be as wide as its panel (the SMS and Gmail modes), and a stretch measured as a share of its
  // width then reached past the panel's edge. So a dropdown swells and leans by a few pixels at most, whatever its
  // width: about 6 px each side, plus 4 px of lean, inside the panel's padding.
  var FIELD_GROW_PX = 12, FIELD_LEAN_PX = 4;
  function fitField(el, p, w) {
    if (el.tagName !== "SELECT") return;
    p.sx.to = Math.min(p.sx.to, 1 + FIELD_GROW_PX / Math.max(w, 1));
    p.tx.to = Math.max(-FIELD_LEAN_PX, Math.min(FIELD_LEAN_PX, p.tx.to));
  }
  // A player's scrubber or volume capsule swells the way Apple's does while you scrub: a few pixels wider, a little
  // taller, whatever its width, so the slider under your finger stays where it is.
  var SEG_GROW_PX = 8;
  function fitSegment(el, p, w) {
    if (!el.classList.contains("gseg")) return;
    p.sx.to = 1 + SEG_GROW_PX / Math.max(w, 1); p.sy.to = 1.07;
  }
  var pressing = null;
  document.addEventListener("pointerdown", function (e) {
    if (calm || e.button) return;
    var el = e.target.closest ? e.target.closest(PRESS) : null;
    if (!el || el.disabled) return;
    // your name in the sidebar is a row of the menu, as the tabs above it: no jelly that swells and follows the
    // pointer (the tabs have none; the sliding lens is their glass). On a phone it is a round button: it keeps it.
    if (el.classList.contains("who-pill") && el.closest(".side-foot") && !(window.matchMedia && matchMedia("(max-width: 900px)").matches)) return;
    // a press inside a dropdown's open list belongs to the list's own pill (select.js), not to the field
    if (el.tagName === "SELECT" && (e.target.closest("option") || el.matches(":open"))) return;
    var p = pressState(el);
    p.held = true; p.x = e.clientX; p.y = e.clientY; p.id = e.pointerId;
    var r = el.getBoundingClientRect(), grow = Math.min(0.06, 4 / Math.max(r.width, 1) + 0.025);   // small things swell more
    p.sx.to = 1 + grow; p.sy.to = 1 + grow * 1.15;
    fitField(el, p, r.width);
    fitSegment(el, p, r.width);
    pressing = el; pressRun(el);
  }, { passive: true });
  document.addEventListener("pointermove", function (e) {
    if (!pressing || e.pointerId !== pressing._press.id) return;
    // pressed on a dropdown field and dragged on into its open list: from there the drag moves the list's pill, so
    // the field lets go (it used to keep stretching toward the pointer, far down the list)
    if (pressing.tagName === "SELECT" && e.target.closest && e.target.closest("option")) { pressEnd({}); return; }
    if (pressing.classList.contains("gseg")) return;    // (holding the scrubber: it swells, the slider does the moving)
    var p = pressing._press, dx = e.clientX - p.x, dy = e.clientY - p.y, r = pressing.getBoundingClientRect();
    var grow = Math.min(0.06, 4 / Math.max(r.width, 1) + 0.025);
    p.tx.to = Math.max(-7, Math.min(7, dx * 0.14)); p.ty.to = Math.max(-5, Math.min(5, dy * 0.14));
    var pull = Math.min(Math.abs(dx) / 300, 0.04), pullY = Math.min(Math.abs(dy) / 220, 0.04);
    p.sx.to = 1 + grow + pull - pullY * 0.4; p.sy.to = 1 + grow * 1.15 + pullY - pull * 0.4;   // stretch the way you pull
    fitField(pressing, p, pressing.offsetWidth);
    pressRun(pressing);
  }, { passive: true });
  function pressEnd(e) {
    if (!pressing || (e.pointerId !== undefined && e.pointerId !== pressing._press.id)) return;
    var p = pressing._press;
    p.held = false; p.sx.to = 1; p.sy.to = 1; p.tx.to = 0; p.ty.to = 0;
    pressRun(pressing); pressing = null;
  }
  document.addEventListener("pointerup", pressEnd, true);
  document.addEventListener("pointercancel", pressEnd, true);
  window.addEventListener("blur", function () { pressEnd({}); });
  // a link held and dragged (Clear, your name, the logo...) stretches like the rest instead of being picked up by
  // the browser as a link to drop somewhere
  document.addEventListener("dragstart", function (e) {
    var t = e.target && e.target.nodeType === 1 ? e.target : e.target && e.target.parentElement;
    if (t && t.closest && t.closest(PRESS)) e.preventDefault();
  });
  // Where an element sits at rest, as if no press spring were stretching it or any of its ancestors (so a list or a
  // calendar opened from a field that is still springing back is placed where the field will be, and stays there).
  window.rsRestRect = function (el) {
    var r = el.getBoundingClientRect(), box = { left: r.left, top: r.top, width: r.width, height: r.height };
    for (var a = el; a && a.nodeType === 1; a = a.parentElement) {
      var p = a._press;
      if (!p || (!p.raf && !a.style.scale)) continue;
      var ar = a.getBoundingClientRect(), sx = p.sx.v || 1, sy = p.sy.v || 1, tx = p.move ? p.tx.v : 0, ty = p.move ? p.ty.v : 0;
      var w = ar.width / sx, h = ar.height / sy, L0 = ar.left + ar.width / 2 - tx - w / 2, T0 = ar.top + ar.height / 2 - ty - h / 2;
      box = { left: L0 + (box.left - ar.left) / sx, top: T0 + (box.top - ar.top) / sy, width: box.width / sx, height: box.height / sy };
    }
    box.right = box.left + box.width; box.bottom = box.top + box.height;
    return box;
  };

  // Opening a page: remember where the click was, so the new page can grow out of that spot (see base.html)
  var leaving = null;          // the page being opened: a second click on the same link meanwhile is a double-click
  window.addEventListener("pageshow", function () { leaving = null; });
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || a.target || a.hasAttribute("download") || a.origin !== location.origin || a.getAttribute("href").charAt(0) === "#") return;
    if (a.pathname === location.pathname) {                 // the same page (or just its filters): no opening animation
      // (the logo on a page before signing in reloads it, but the page stays still: base.html's home-still)
      if (pubCard()) try { sessionStorage.setItem("roadsense-home", JSON.stringify({ t: Date.now() })); } catch (err) {}
      return;
    }
    // it is already opening: the second click would start it again, cutting its zoom short
    if (leaving && leaving.href === a.href && Date.now() - leaving.t < 1500) { e.preventDefault(); return; }
    var going = a.href;     // (only once nothing else has kept the link from opening)
    setTimeout(function () { if (!e.defaultPrevented) leaving = { href: going, t: Date.now() }; }, 0);
    var r = a.getBoundingClientRect();
    try {
      if (CROSS_VT && !calm && document.querySelector(".main")) {
        // anything that opens another page of the app (a record, "View records", a menu tab, your name...): the page
        // grows out of what was clicked (Apple's zoom; see base.html and pageswap below)
        zoomTo(a);
      } else if (RECORD.test(a.pathname) && !calm && document.querySelector(".main")) {
        // the same zoom where the browser cannot morph pages (Firefox): a sheet grows out of the pill to fill the
        // page, and the record's page then appears on it
        e.preventDefault();
        var href = a.href;
        sessionStorage.setItem(RETURN_KEY, JSON.stringify({ href: a.pathname + a.search, scroll: 0, x: -1, y: -1, t: Date.now() }));
        sheet(r, mainBox(), 0, function () { window.location.href = href; });
      } else if (CROSS_VT && !calm && document.querySelector(".main")) {
        // another page of the app (a menu tab, a link): the page you are on dissolves into the next, as Apple's
        // glass "materialises" (see base.html and pageswap below)
        sessionStorage.setItem("roadsense-vt", JSON.stringify({ kind: "page", to: a.pathname + a.search, t: Date.now() }));
      } else if (CROSS_VT && !calm && pubCard()) {
        // the pages before signing in: the same open and close, between their cards (pubZoom below)
        pubZoom(a);
      } else {
        sessionStorage.setItem("roadsense-open", JSON.stringify({ x: r.left + r.width / 2, y: r.top + r.height / 2, t: Date.now() }));
      }
      // and where it was opened from, for the Back button of the page that opens
      sessionStorage.setItem(BACK_KEY, JSON.stringify({ to: a.pathname, href: location.pathname + location.search,
        label: (document.title.split(" | ")[0] || "").trim(), x: r.left + r.width / 2, y: r.top + r.height / 2,
        scroll: window.scrollY, t: Date.now() }));
    } catch (err) {}
  });

  // A form sent from a page that comes straight back to it (delete, undo, verify, deactivate...) returns to the same
  // place on the page, as an Apple list keeps its place; the browser alone would jump to the top.
  var KEEP_KEY = "roadsense-keep-scroll";
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (!f || (f.method || "").toLowerCase() !== "post" || f.id === "logout-form") return;
    try { sessionStorage.setItem(KEEP_KEY, JSON.stringify({ at: location.pathname + location.search, y: window.scrollY, t: Date.now() })); } catch (err) {}
  }, true);
  (function () {
    var k = null;
    try { k = JSON.parse(sessionStorage.getItem(KEEP_KEY) || "null"); sessionStorage.removeItem(KEEP_KEY); } catch (err) {}
    if (!k || Date.now() - k.t > 15000 || k.at !== location.pathname + location.search || !k.y) return;
    var put = function () { window.scrollTo(0, Math.min(k.y, document.documentElement.scrollHeight - innerHeight)); };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", put); else put();
  })();

  // Back (templates/_back.html). It goes to the page this one was opened from, with its filters, and is named after
  // it. Pressing it closes this page back into the spot it was opened from, like an iOS screen zooming back into
  // its cell; the page underneath then comes back scrolled to where it was, and the row you opened lights up.
  var BACK_KEY = "roadsense-back", RETURN_KEY = "roadsense-return";
  // Chrome and Edge can morph one page into the next (cross-document view transitions)
  var CROSS_VT = !window.__rsNoMorph && "onpageswap" in window && !!(window.CSS && CSS.supports && CSS.supports("view-transition-name", "a"));
  var RECORD = /^\/(admin|me)\/violations\/\d+$/, zoomFrom = null;
  window.rsPageMorph = CROSS_VT && !calm;          // the sidebar's drag-to-open uses the same page change
  // A clear stand-in over what was clicked is what the browser morphs, never the pill or tab itself: a glass control
  // that takes part in a morph is drawn without its glass for that moment (it looked flat and pressed in), and the
  // clicked control stays where it is, untouched, under the page growing out of it.
  function standIn(r) {
    var g = document.createElement("div");
    g.className = "vt-ghost";
    g.style.cssText = "left:" + r.left + "px;top:" + r.top + "px;width:" + r.width + "px;height:" + r.height + "px";
    document.body.appendChild(g);
    return g;
  }
  window.rsGhost = standIn;
  function zoomTo(a) {
    // Opened from the menu (a tab, your name), not from within the page: the page you are on closes into its own
    // tab (or your name) as the next one opens out of the one you pressed, the way an app closes into its icon.
    // Opened from within the page (a record's pill, "View records"), the page stays behind it, as on iOS.
    var shut = null;
    if (!(a.closest && a.closest(".main"))) {
      var cur = document.querySelector('.side nav a[aria-current="page"], .side .who-pill[aria-current="page"]');
      var cr = cur && cur.getBoundingClientRect();
      if (cr && cr.width && cr.bottom > 0 && cr.top < innerHeight && cr.right > 0 && cr.left < innerWidth)
        shut = { l: cr.left, t: cr.top, w: cr.width, h: cr.height, href: cur.getAttribute("href") };
    }
    zoomFrom = standIn(a.getBoundingClientRect());
    if (window.rsRememberLens) window.rsRememberLens();
    // where the page sits, in case the next page is not drawn yet when the morph has to start (base.html)
    var mm = document.querySelector(".main"), mr = mm && mm.getBoundingClientRect(), main = null;
    if (mr && mr.width) { var top = Math.max(0, mr.top), bot = Math.min(innerHeight, mr.bottom); if (bot > top) main = { l: mr.left, t: top, w: mr.width, h: bot - top }; }
    sessionStorage.setItem("roadsense-vt", JSON.stringify({ kind: "open", to: a.pathname + a.search, shut: shut, main: main, t: Date.now() }));
  }
  // signing out (or arriving signed out): the lists forget the rows chosen in them, the menu its tab, Back its way
  function forget() {
    try {
      for (var i = sessionStorage.length - 1; i >= 0; i--) {
        var k = sessionStorage.key(i);
        if (/^roadsense-(row:|last-tab|back|nav-pill|keep-scroll|return)/.test(k)) sessionStorage.removeItem(k);
      }
    } catch (err) {}
  }
  window.rsForget = forget;
  if (!document.querySelector(".shell")) forget();
  // The pages before signing in have no app frame: their card (or the home page's hero) is what opens and closes.
  // As on Apple's: the next card always opens out of exactly what you pressed (a pill at the top or at the bottom of
  // the card, wherever it is). Only a way back ("Back to log in", "Cancel": data-close) closes this card, into the
  // pill that opened it on the page you go back to (remembered here: where to, from where, and the pill pressed).
  var PUB_KEY = "roadsense-pub-trail";
  function pubCard() { return !document.querySelector(".main") && document.querySelector(".auth-card, .hero"); }
  function pubZoom(a) {
    var t = null, here = location.pathname, dest = a.pathname, r = a.getBoundingClientRect();
    try { t = JSON.parse(sessionStorage.getItem(PUB_KEY) || "null"); } catch (err) {}
    if (a.hasAttribute("data-close")) {
      var known = t && t.to === here && t.from === dest && Date.now() - t.t < 30 * 60000;
      sessionStorage.setItem("roadsense-vt", JSON.stringify({ kind: "back", pub: 1, to: dest + a.search, detail: here,
        x: known ? t.x : -1, y: known ? t.y : -1, t: Date.now() }));
      sessionStorage.setItem(PUB_KEY, JSON.stringify(known ? t.prev || null : null));
      return;
    }
    zoomFrom = standIn(r);
    sessionStorage.setItem("roadsense-vt", JSON.stringify({ kind: "open", pub: 1, to: dest + a.search, t: Date.now() }));
    var prev = t && t.to === here ? { to: t.to, from: t.from, x: t.x, y: t.y, t: t.t } : null;
    sessionStorage.setItem(PUB_KEY, JSON.stringify({ to: dest, from: here, x: r.left + r.width / 2, y: r.top + r.height / 2, t: Date.now(), prev: prev }));
  }
  window.rsZoomTo = function (a) { if (window.rsPageMorph) { try { zoomTo(a); } catch (err) {} return true; } return false; };
  // The page is being left: name the end of the morph that is on this page, or let the change happen plainly.
  window.addEventListener("pageswap", function (e) {
    if (!e.viewTransition) return;
    e.viewTransition.ready.catch(function () {});        // a change that is let through plainly is not an error
    e.viewTransition.finished.catch(function () {});     // (nor one cut short by a second click)
    if (e.viewTransition.updateCallbackDone) e.viewTransition.updateCallbackDone.catch(function () {});
    var k = null, act = e.activation, dest = null;
    try { k = JSON.parse(sessionStorage.getItem("roadsense-vt") || "null"); } catch (err) {}
    try { if (act && act.entry && act.entry.url) { var u = new URL(act.entry.url); dest = u.pathname + u.search; } } catch (err) {}
    // the browser's own Back button, from a record to the list it was opened from: the same zoom back
    if (!k && act && act.navigationType === "traverse" && dest && RECORD.test(location.pathname)) {
      var s = cameFrom();
      if (s && s.href === dest) {
        k = { kind: "back", to: dest, detail: location.pathname, scroll: s.scroll, x: s.x, y: s.y, t: Date.now() };
        try { sessionStorage.setItem("roadsense-vt", JSON.stringify(k)); } catch (err) {}
      }
    }
    var fresh = k && Date.now() - k.t < 6000 && (k.kind === "logout" || !dest || dest === k.to);
    if (fresh && k.kind === "logout") return;          // the whole screen closes into the button: nothing to name (style.css)
    var card = k && k.pub ? document.querySelector(".auth-card, .hero") : null;      // (a page before signing in)
    var from = !fresh ? null : k.kind === "open" ? zoomFrom : (k.kind === "back" || k.kind === "page") ? (document.querySelector(".main") || card) : null;
    if (!from) {
      try { sessionStorage.removeItem("roadsense-vt"); } catch (err) {}
      e.viewTransition.skipTransition();
      return;
    }
    from.style.viewTransitionName = k.kind === "page" ? "rs-page-out" : k.kind === "logout" ? "rs-out" : "rs-card";
    // the page you leave from the menu closes into its tab (base.html puts the other end there)
    var m = document.querySelector(".main") || card;
    if (k.kind === "open" && k.shut && m && from !== m) m.style.viewTransitionName = "rs-shut";
    // opened from within the page (a record's pill): the page stays under the one growing out of it until covered
    // (before signing in the whole page cross-fades instead, background and all: style.css)
    else if (k.kind === "open" && m && from !== m && !k.pub) m.style.viewTransitionName = "rs-under";
  });
  window.addEventListener("pageshow", function () {
    if (zoomFrom) { zoomFrom.style.viewTransitionName = ""; if (zoomFrom.className === "vt-ghost") zoomFrom.remove(); zoomFrom = null; }
    var m = document.querySelector(".main") || document.querySelector(".auth-card, .hero");
    if (m && /^rs-(shut|under|card)$/.test(m.style.viewTransitionName)) m.style.viewTransitionName = "";
  });
  function cameFrom() {
    try {
      var s = JSON.parse(sessionStorage.getItem(BACK_KEY) || "null");
      if (s && s.to === location.pathname && typeof s.href === "string" && s.href.charAt(0) === "/" && s.href.charAt(1) !== "/") return s;
    } catch (err) {}
    return null;
  }
  function setupBack() {
    // the back pill, and any other way back on the page (a Cancel): all go to the exact page you came from
    var s = cameFrom();
    if (!s) return;
    Array.prototype.forEach.call(document.querySelectorAll("a[data-back]"), function (a) {
      a.setAttribute("href", s.href);
      var label = a.querySelector(".bk-label");
      if (label && s.label && s.label.length <= 40) label.textContent = s.label;
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setupBack); else setupBack();
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest("a[data-back]") : null;
    if (!a || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();                                   // (so no "open" animation is recorded for it either)
    var href = a.getAttribute("href"), s = cameFrom(), d = document.documentElement;
    var go = function () { window.location.href = href; };
    try {
      sessionStorage.setItem(RETURN_KEY, JSON.stringify({ href: href, scroll: s ? s.scroll : 0, x: s ? s.x : -1,
        y: s ? s.y : -1, t: Date.now() }));
    } catch (err) {}
    playIcon(a);
    var m = document.querySelector(".main");
    if (CROSS_VT && !calm && m) {
      if (window.rsRememberLens) window.rsRememberLens();
      try {
        sessionStorage.removeItem(RETURN_KEY);
        // (after "Deactivate instead": close into that driver's button on the list rather than the trash can)
        var into = JSON.parse(sessionStorage.getItem("roadsense-back-into") || "null");
        sessionStorage.removeItem("roadsense-back-into");
        sessionStorage.setItem("roadsense-vt", JSON.stringify({ kind: "back", to: href, detail: location.pathname,
          into: into && Date.now() - into.t < 5000 ? into.into : null, scroll: s ? s.scroll : 0,
          x: s ? s.x : -1, y: s ? s.y : -1, t: Date.now() }));     // (which of several links to it was pressed)
      } catch (err) {}
      go();
      return;
    }
    // no morph between pages: the list that opens shrinks a sheet into the pill (the script in app.html)
    try {
      sessionStorage.setItem(RETURN_KEY, JSON.stringify({ href: href, scroll: s ? s.scroll : 0, x: s ? s.x : -1,
        y: s ? s.y : -1, zoom: !calm, detail: location.pathname, t: Date.now() }));
    } catch (err) {}
    go();
  }, true);

  // The sheet of the zoom where pages cannot morph: a plain page-coloured card that grows from one box to another
  // (or shrinks, with fade: 1), on the same spring as the morph. window.rsSheet lets app.html use it too.
  function mainBox() {
    var m = document.querySelector(".main"), r = m.getBoundingClientRect();
    return { left: r.left, top: Math.max(0, r.top), width: r.width, height: Math.min(window.innerHeight, r.bottom) - Math.max(0, r.top) };
  }
  function sheet(from, to, fade, done) {
    var el = document.createElement("div");
    el.className = "zoom-sheet";
    document.body.appendChild(el);
    var box = function (b, rad) { return { left: b.left + "px", top: b.top + "px", width: b.width + "px", height: b.height + "px", borderRadius: rad }; };
    var a = box(from, fade ? "0px" : Math.min(from.height / 2, 22) + "px"), z = box(to, fade ? Math.min(to.height / 2, 22) + "px" : "0px");
    a.opacity = 1; z.opacity = fade ? 0 : 1;
    var spring = "", dur = 700;                               // the app's one open/close spring (style.css)
    try { spring = getComputedStyle(document.documentElement).getPropertyValue("--spring-zoom").trim(); } catch (err) {}
    var anim;
    try { anim = el.animate([a, z], { duration: dur, easing: spring || "cubic-bezier(.22, 1.12, .36, 1)", fill: "forwards" }); }
    catch (err) { anim = el.animate([a, z], { duration: 520, easing: "cubic-bezier(.22, 1.12, .36, 1)", fill: "forwards" }); }
    anim.onfinish = function () { if (done) done(); if (fade) el.remove(); };
    window.addEventListener("pageshow", function (ev) { if (ev.persisted) el.remove(); }, { once: true });
    return el;
  }
  window.rsSheet = sheet;

  // Refraction: every glass control bends the light at its rim, as Apple's Liquid Glass does.
  // For each control an SVG filter is made that does what its CSS blur did and more: the middle is frosted (the same
  // blur), and along the rim the backdrop is seen sharp and bent, by a displacement map the shape of the control's
  // outline (strongest at the edge, fading inward). style.css writes every frosted glass as var(--rf, blur(..)), so
  // setting --rf swaps the plain blur for this filter. Filters are shared between controls of the same size and
  // remade when a size changes. Only Chrome and Edge can bend a backdrop with an SVG filter; other browsers keep
  // the frosted glass as it is.
  var chromium = !!(window.chrome || (navigator.userAgentData && navigator.userAgentData.brands &&
                    navigator.userAgentData.brands.some(function (b) { return /Chromium/i.test(b.brand); })));
  var clearer = window.matchMedia && window.matchMedia("(prefers-reduced-transparency: reduce), (prefers-contrast: more)").matches;
  // content glass (panels, cards and the notification banners) is for reading and stays unbent; the dialog's dimmed
  // backdrop is not a control
  var CONTENT = ".panel, .stat, .facts > div, .page-head, .hero, .auth-card, #zv, .banner";
  var NS = "http://www.w3.org/2000/svg", rfSvg = null, maps = {}, nmaps = 0, queue = [], busy = false, seen = new WeakSet(), sizer = null;

  function mapFor(w, h, rad, blur) {
    var key = w + "x" + h + "r" + rad + "b" + blur;
    if (maps[key]) return maps[key];
    var side = Math.min(w, h), r = Math.max(1, Math.min(rad, side / 2));
    var rim = Math.max(5, Math.min(12, side * 0.3));
    var R = Math.min(Math.max(r, rim), side / 2);           // the map's corners are never tighter than its rim
    var c = document.createElement("canvas"); c.width = w; c.height = h;
    var g = c.getContext("2d"), img = g.createImageData(w, h), d = img.data;
    // red and green: which way to bend (128 = not at all); blue: how much of the sharp, bent rim shows over the frost
    for (var i = 0; i < d.length; i += 4) { d[i] = 128; d[i + 1] = 128; d[i + 2] = 0; d[i + 3] = 255; }
    function px(x, y) {
      var X = x + .5, Y = y + .5;
      var cx = Math.min(Math.max(X, R), w - R), cy = Math.min(Math.max(Y, R), h - R);
      var vx = X - cx, vy = Y - cy, dist = Math.sqrt(vx * vx + vy * vy);
      var inside = R - dist;                                 // how far in from the outline
      if (inside >= rim || !dist) return;
      var t = inside <= 0 ? 1 : 1 - inside / rim, m = t * t / dist;
      var k = (y * w + x) * 4;
      d[k] = 128 - vx * m * 127; d[k + 1] = 128 - vy * m * 127; d[k + 2] = Math.round(255 * Math.sqrt(t));
    }
    var band = Math.ceil(R) + 1, x, y;                       // only the band along the outline needs working out
    for (y = 0; y < h; y++) {
      if (y < band || y >= h - band) { for (x = 0; x < w; x++) px(x, y); }
      else { for (x = 0; x < band; x++) px(x, y); for (x = Math.max(band, w - band); x < w; x++) px(x, y); }
    }
    g.putImageData(img, 0, 0);
    if (!rfSvg) {
      rfSvg = document.createElementNS(NS, "svg");
      rfSvg.id = "rs-rf-svg"; rfSvg.setAttribute("aria-hidden", "true"); rfSvg.setAttribute("width", "0"); rfSvg.setAttribute("height", "0");
      rfSvg.style.cssText = "position:absolute;width:0;height:0;overflow:hidden;pointer-events:none";
      document.body.appendChild(rfSvg);
    }
    var id = "rs-rf-" + (nmaps++);
    var strength = Math.round(Math.max(10, Math.min(24, side * 0.36)));     // small controls bend less than big bars
    var soft = Math.min(1.2, blur * 0.12).toFixed(2);                          // the bent rim is glass, not a mirror
    var f = document.createElementNS(NS, "filter");
    f.setAttribute("id", id); f.setAttribute("x", "0"); f.setAttribute("y", "0");
    f.setAttribute("width", "100%"); f.setAttribute("height", "100%");
    f.setAttribute("primitiveUnits", "userSpaceOnUse"); f.setAttribute("color-interpolation-filters", "sRGB");
    f.innerHTML =
      '<feImage x="0" y="0" width="' + w + '" height="' + h + '" preserveAspectRatio="none" result="map" href="' + c.toDataURL() + '"/>' +
      '<feDisplacementMap in="SourceGraphic" in2="map" scale="' + strength + '" xChannelSelector="R" yChannelSelector="G" result="bent"/>' +
      (blur > 0
        ? '<feGaussianBlur in="bent" stdDeviation="' + soft + '" edgeMode="duplicate" result="bentSoft"/>' +
          '<feGaussianBlur in="SourceGraphic" stdDeviation="' + blur + '" edgeMode="duplicate" result="frost"/>' +
          '<feColorMatrix in="map" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 1 0 0" result="rimA"/>' +
          '<feComposite in="bentSoft" in2="rimA" operator="in" result="rim"/>' +
          '<feComposite in="rim" in2="frost" operator="over"/>'
        : '');
    rfSvg.appendChild(f);
    return (maps[key] = "url(#" + id + ")");
  }

  function radiusOf(cs, w, h) {
    var v = cs.borderTopLeftRadius || "0", n = parseFloat(v) || 0;
    if (/%/.test(v)) n = n / 100 * Math.min(w, h);
    return Math.round(Math.min(n, Math.min(w, h) / 2));
  }
  function refract(el) {
    if (!el.isConnected) return;
    if (rfSvg && !rfSvg.isConnected) document.body.appendChild(rfSvg);   // a script replaced the page's body: keep the filters
    var w = Math.round(el.offsetWidth), h = Math.round(el.offsetHeight);
    if (w < 8 || h < 8 || w * h > 1500000) { el.style.removeProperty("--rf"); return; }
    // the blur this control has without the filter (it can change with the control's state, so look each time)
    var had = el.style.getPropertyValue("--rf");
    if (had) el.style.removeProperty("--rf");
    var cs = getComputedStyle(el), bf = cs.backdropFilter || cs.webkitBackdropFilter || "";
    if (bf === "none") return;                        // its glass was turned off (a reduced-transparency setting, say)
    var m = /blur\(([\d.]+)px\)/.exec(bf), blur = m ? Math.round(parseFloat(m[1])) : 0;
    el.style.setProperty("--rf", mapFor(w, h, radiusOf(cs, w, h), blur));
  }
  function drain() {                                   // a few maps per frame, so a page full of buttons never stutters
    busy = false;
    var until = performance.now() + 6;
    while (queue.length && performance.now() < until) refract(queue.shift());
    if (queue.length) { busy = true; requestAnimationFrame(drain); }
  }
  function later(el) { if (queue.indexOf(el) < 0) queue.push(el); if (!busy) { busy = true; requestAnimationFrame(drain); } }

  function isGlass(el) {
    if (seen.has(el) || el.matches(CONTENT)) return false;
    var cs = getComputedStyle(el), bf = cs.backdropFilter || cs.webkitBackdropFilter || "none";
    return bf !== "none" && bf.indexOf("url(") < 0 && /blur|saturate|brightness/.test(bf);
  }
  function scan(root) {
    if (!root || root.nodeType !== 1) return;
    var list = [root].concat(Array.prototype.slice.call(root.querySelectorAll("*")));
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (el.namespaceURI === NS || !isGlass(el)) continue;
      seen.add(el); sizer.observe(el); later(el);
    }
  }
  // A dropdown's open list (::picker(select)) is drawn by the browser, and Chrome ignores an SVG filter on its
  // backdrop. So when a list opens, a glass layer that can bend opens in the top layer just before it (so it sits
  // right behind it) and follows it every frame: its place, its spring as it grows open, its fade as it closes.
  // While it is there the list itself is clear (select.rf-ghost in style.css), and this layer is the glass.
  var ghost = null, ghostFor = null, ghostRaf = 0;
  // and as it opens, the list leaves its field on a neck of the same glass that thins and breaks (liquid.js); as it
  // closes, the neck forms again while the list goes back into the field
  var listNeck = null, openedAt = 0;
  function neckTo(select, b) {
    if (!window.RSLiquid || calm) return;
    if (!listNeck) listNeck = window.RSLiquid.layer("lq-list");
    // (the field where it rests: pressed, it swells and springs back, and its edge would run over the neck)
    var f = window.rsRestRect ? window.rsRestRect(select) : select.getBoundingClientRect();
    var now = performance.now(), open = select.matches(":open"), k;
    if (!openedAt) openedAt = now;
    if (open) k = window.RSLiquid.ease((now - openedAt) / 520);
    else k = 0.9 * Math.sin(Math.PI * Math.max(0, Math.min(1, 1 - b.op)));
    listNeck.draw([{ a: { left: f.left, top: f.top, right: f.right, bottom: f.bottom },
                     b: { left: b.r.left, top: b.r.top, right: b.r.right, bottom: b.r.bottom }, k: k }]);
    listNeck.el.style.opacity = open ? "1" : String(Math.min(1, b.op * 1.5 + 0.2));
  }
  function listBox(select) {
    var ref = select.querySelector(".sel-ref");
    if (!ref || !ref.offsetWidth) return null;
    var r = ref.getBoundingClientRect(), ow = ref.offsetWidth, oh = ref.offsetHeight;
    var pk = getComputedStyle(select, "::picker(select)");
    return { r: r, w: ow + 2, h: oh + 2, sx: r.width / ow || 1, sy: r.height / oh || 1,
             op: parseFloat(pk.opacity), rad: pk.borderTopLeftRadius };
  }
  function followList() {
    ghostRaf = 0;
    var select = ghostFor;
    if (!select || !ghost) return;
    var b = listBox(select);
    if (!b || (!select.matches(":open") && b.op < 0.01)) { endGhost(); return; }
    var st = ghost.style;
    st.left = (b.r.left - b.sx) + "px"; st.top = (b.r.top - b.sy) + "px";
    st.width = b.w + "px"; st.height = b.h + "px";
    st.transform = "scale(" + b.sx.toFixed(4) + "," + b.sy.toFixed(4) + ")";
    st.opacity = b.op; st.borderRadius = b.rad;
    var bf = "";
    try { bf = getComputedStyle(select, "::picker(select)").getPropertyValue("--list-blur"); } catch (e) {}
    st.setProperty("--rf", mapFor(Math.round(b.w), Math.round(b.h), 24, parseFloat(bf) || 28));
    neckTo(select, b);
    ghostRaf = requestAnimationFrame(followList);
  }
  function endGhost() {
    cancelAnimationFrame(ghostRaf); ghostRaf = 0;
    if (listNeck) listNeck.hide();
    openedAt = 0;
    if (ghostFor) ghostFor.classList.remove("rf-ghost");
    ghostFor = null;
    if (ghost && ghost.matches(":popover-open")) ghost.hidePopover();
  }
  function beforeList(select) {
    if (select.matches(":open") || select.disabled) return;          // already open: this press closes it
    if (!ghost) {
      ghost = document.createElement("div");
      ghost.className = "sel-glass"; ghost.setAttribute("popover", "manual"); ghost.setAttribute("aria-hidden", "true");
      document.body.appendChild(ghost);
    }
    endGhost();
    ghost.style.opacity = "0";
    ghost.showPopover();                                             // in the top layer first, so the list opens above it
    ghostFor = select;
    select.classList.add("rf-ghost");
    // follow it once it has opened (a press that does not open it is dropped on the next frames)
    var tries = 0;
    (function wait() {
      if (ghostFor !== select) return;
      if (select.matches(":open")) { followList(); return; }
      if (++tries > 20) { endGhost(); return; }
      requestAnimationFrame(wait);
    })();
  }
  function startRefraction() {
    if (!chromium || clearer || !window.ResizeObserver) return;
    if (HTMLElement.prototype.hasOwnProperty("popover") && window.CSS && CSS.supports("appearance", "base-select")) {
      document.addEventListener("pointerdown", function (e) {
        var select = e.button === 0 && e.target.closest && e.target.closest("select.has-lens");
        if (select) beforeList(select);
      }, true);
      document.addEventListener("keydown", function (e) {
        var select = e.target && e.target.matches && e.target.matches("select.has-lens") && e.target;
        if (select && /^( |Enter|ArrowDown|ArrowUp)$/.test(e.key)) beforeList(select);
      }, true);
    }

    sizer = new ResizeObserver(function (entries) { entries.forEach(function (e) { later(e.target); }); });
    var idle = window.requestIdleCallback || function (fn) { return setTimeout(fn, 60); };
    idle(function () {
      scan(document.body);
      // controls made later (the player's bar, messages, the live status pill) get their map when they appear
      new MutationObserver(function (records) {
        records.forEach(function (r) { for (var i = 0; i < r.addedNodes.length; i++) scan(r.addedNodes[i]); });
      }).observe(document.body, { childList: true, subtree: true });
      // While a page opens (after logging in, or from a click) every blur is switched off so the motion stays smooth,
      // and a control seen then looks like no glass at all. Look again once the opening has finished.
      var again = 0;
      new MutationObserver(function () {
        var d = document.documentElement;
        if (d.hasAttribute("data-launch") || d.classList.contains("app-open") || d.classList.contains("app-close")) return;
        clearTimeout(again); again = setTimeout(function () { scan(document.body); }, 60);
      }).observe(document.documentElement, { attributes: true, attributeFilter: ["class", "data-launch"] });
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", startRefraction); else startRefraction();

  // Scrollbars as on a Mac or an iPhone (style.css): shown while something scrolls, faded out about a second after it
  // stops, brought back by pointing at the edge where the bar lives, and shown for a moment when a list that can slide
  // sideways (or the page) first appears, so you know there is more. The fade is --sb-a, from 0 (hidden) to 1.
  (function () {
    var IN_MS = 120, OUT_MS = 320, STAY_MS = 900, EDGE = 16, bars = new WeakMap();
    function bar(el) { var b = bars.get(el); if (!b) { b = { a: 0, to: 0, raf: 0, timer: 0, near: false }; bars.set(el, b); } return b; }
    function paintBar(el, a) { if (a > 0) el.style.setProperty("--sb-a", a.toFixed(3)); else el.style.removeProperty("--sb-a"); }
    function fade(el, to) {
      var b = bar(el);
      b.to = to;
      if (calm) { b.a = to; paintBar(el, to); return; }
      if (b.raf || b.a === to) return;
      var last = performance.now();
      var tick = function (now) {
        var step = (now - last) / (b.to > b.a ? IN_MS : OUT_MS); last = now;
        b.a = b.to > b.a ? Math.min(b.to, b.a + step) : Math.max(b.to, b.a - step);
        paintBar(el, b.a);
        b.raf = b.a === b.to ? 0 : requestAnimationFrame(tick);
      };
      b.raf = requestAnimationFrame(tick);
    }
    function show(el, ms) {
      var b = bar(el);
      fade(el, 1);
      clearTimeout(b.timer);
      b.timer = setTimeout(function () { if (!b.near) fade(el, 0); }, ms || STAY_MS);
    }
    document.addEventListener("scroll", function (e) {
      var el = e.target === document ? document.documentElement : e.target;
      if (el && el.nodeType === 1) show(el);
    }, { capture: true, passive: true });
    // pointing at the edge where a bar lives: the page's right edge, or the bottom or right edge of a box that scrolls
    function barsAt(e) {
      var d = document.documentElement, found = [];
      if (d.scrollHeight > d.clientHeight + 1 && e.clientX >= d.clientWidth - EDGE) found.push(d);
      for (var el = e.target, n = 0; el && el.nodeType === 1 && el !== d && el !== document.body && n < 8; el = el.parentElement, n++) {
        var sx = el.scrollWidth > el.clientWidth + 1, sy = el.scrollHeight > el.clientHeight + 1;
        if (!sx && !sy) continue;
        var o = getComputedStyle(el);
        if (!/auto|scroll/.test(o.overflowX + o.overflowY)) continue;
        var r = el.getBoundingClientRect();
        if ((sx && e.clientY >= r.bottom - EDGE) || (sy && e.clientX >= r.right - EDGE)) found.push(el);
      }
      return found;
    }
    var near = [], pending = null;
    document.addEventListener("pointermove", function (e) {
      if (e.pointerType !== "mouse") return;
      if (pending) { pending = e; return; }
      pending = e;
      requestAnimationFrame(function () {
        var ev = pending; pending = null;
        var now = barsAt(ev);
        near.forEach(function (el) { if (now.indexOf(el) < 0) { bar(el).near = false; show(el, 600); } });
        now.forEach(function (el) { var b = bar(el); b.near = true; clearTimeout(b.timer); fade(el, 1); });
        near = now;
      });
    }, { passive: true });
    document.documentElement.addEventListener("pointerleave", function () {
      near.forEach(function (el) { bar(el).near = false; show(el, 600); }); near = [];
    });
    // a list (or the page) with more than fits shows its bar for a moment when it appears
    function flash() {
      var d = document.documentElement;
      if (d.scrollHeight > d.clientHeight + 1) show(d, 1200);
      Array.prototype.forEach.call(document.querySelectorAll(".table-wrap"), function (w) {
        if (w.scrollWidth > w.clientWidth + 1) show(w, 1200);
      });
    }
    if (document.readyState === "complete") flash(); else window.addEventListener("load", flash);
  })();

  // The light on the glass follows the pointer: every glass surface, not only the buttons.
  var LIT = BUTTONS + ", .gseg, .gbar > .gbtn, .gbig, .cal-nav, .chip, .status, .side, .flash, .banner, .rs-confirm-card, .cal, .review-why, " +
            ".appearance, .camview, .side nav a, .sw, .public-top, .pk-row, .faceid-note, select, textarea, input:not([type=checkbox]):not([type=radio]):not([type=hidden])";
  document.addEventListener("pointermove", function (e) {
    // the piece under the pointer and the glass it sits on (a menu item and the sidebar) both follow it
    var b = e.target.closest ? e.target.closest(LIT) : null;
    while (b) {
      var r = b.getBoundingClientRect();
      b.style.setProperty("--mx", ((e.clientX - r.left) / r.width * 100).toFixed(1) + "%");
      b.style.setProperty("--my", ((e.clientY - r.top) / r.height * 100).toFixed(1) + "%");
      b = b.parentElement ? b.parentElement.closest(LIT) : null;
    }
  }, { passive: true });
})();
