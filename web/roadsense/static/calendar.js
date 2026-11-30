/* Liquid Glass calendar for every date field (input type=date).
   Chrome's own calendar cannot be styled, so this one replaces it. The field keeps working as before (you can
   still type a date, and the form still sends YYYY-MM-DD); clicking it opens a glass calendar that springs out of
   the field, and the field's calendar icon plays a short move. The chosen day is a glass lens that moves exactly
   like the sidebar's: spring physics, a stretch as it speeds up, a swell while pressed. Hold a day and drag: the lens
   follows your pointer across the month; let go and it drops onto the nearest day, which is chosen. Only the left
   button moves it. Months slide left and right. Keyboard: arrows move by day or week, Page Up and
   Page Down by month, Home and End to the week's ends, Enter chooses, Esc closes. */
(function () {
  "use strict";
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  var canPopover = typeof HTMLElement !== "undefined" && HTMLElement.prototype.hasOwnProperty("popover");
  if (!canPopover) return;                                    // very old browsers keep their own calendar

  var ICON = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="5" width="17" height="15.5" rx="3.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/><circle class="cal-dot" cx="12" cy="15" r="1.3" fill="currentColor" stroke="none"/></svg>';
  var CHEV = function (d) { return '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="' + (d < 0 ? "M15 5l-7 7 7 7" : "M9 5l7 7-7 7") + '"/></svg>'; };

  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (eps) { return Math.abs(this.v - this.to) < eps && Math.abs(this.s) < eps * 20; };

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function iso(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function parse(v) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || "");
    if (!m) return null;
    var d = new Date(+m[1], +m[2] - 1, +m[3]);
    return isNaN(d) ? null : d;
  }
  function same(a, b) { return a && b && a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate(); }
  function addDays(d, n) { return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n); }
  function addMonths(d, n) {
    var t = new Date(d.getFullYear(), d.getMonth() + n, 1), last = new Date(t.getFullYear(), t.getMonth() + 1, 0).getDate();
    return new Date(t.getFullYear(), t.getMonth(), Math.min(d.getDate(), last));
  }

  /* one calendar, shared by all date fields (only one can be open at a time) */
  var cal, title, grid, lens, prevBtn, nextBtn, todayBtn, clearBtn, field = null, view = null, focusDay = null, closing = 0;
  var lastClose = { input: null, t: 0 };
  /* the lens: springs for its centre and its press swell, like the sidebar's */
  var X = new Spring(0), Y = new Spring(0), LIFT = new Spring(0), lensW = 40, lensH = 38, raf = 0, last = 0;
  var dragging = false, start = null, pressed = null, goalBtn = null, swallowClick = false, viaKeys = false, byKeys = false;          // a click on the field that just closed it should not reopen it

  function build() {
    cal = document.createElement("div");
    cal.className = "cal";
    cal.setAttribute("popover", "auto");
    cal.setAttribute("role", "dialog");
    cal.setAttribute("aria-label", "Choose a date");
    cal.innerHTML =
      '<div class="cal-head">' +
      '<button type="button" class="cal-nav" data-step="-1" aria-label="Previous month">' + CHEV(-1) + '</button>' +
      '<div class="cal-title" aria-live="polite"></div>' +
      '<button type="button" class="cal-nav" data-step="1" aria-label="Next month">' + CHEV(1) + '</button>' +
      '</div>' +
      '<div class="cal-week" aria-hidden="true"><span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span></div>' +
      '<div class="cal-body"><div class="cal-lens" aria-hidden="true"></div><div class="cal-grid" role="grid"></div></div>' +
      '<div class="cal-foot"><button type="button" class="cal-btn-text" data-act="clear">Clear</button>' +
      '<button type="button" class="cal-btn-text" data-act="today">Today</button></div>';
    document.body.appendChild(cal);
    title = cal.querySelector(".cal-title");
    grid = cal.querySelector(".cal-grid");
    lens = cal.querySelector(".cal-lens");
    prevBtn = cal.querySelector('[data-step="-1"]');
    nextBtn = cal.querySelector('[data-step="1"]');
    todayBtn = cal.querySelector('[data-act="today"]');
    clearBtn = cal.querySelector('[data-act="clear"]');

    prevBtn.addEventListener("click", function () { shift(-1); });
    nextBtn.addEventListener("click", function () { shift(1); });
    todayBtn.addEventListener("click", function () { choose(new Date()); });
    clearBtn.addEventListener("click", function () { setValue(""); close(); });

    /* press, drag, let go (left button only; a right click leaves it alone) */
    grid.addEventListener("dragstart", function (e) { e.preventDefault(); });
    grid.addEventListener("contextmenu", function (e) { if (e.target.closest(".cal-day")) e.preventDefault(); });
    grid.addEventListener("pointerdown", function (e) {
      var b = e.target.closest("button.cal-day");
      if (!b || e.button || b.disabled || e.ctrlKey || e.metaKey) return;
      pressed = b; start = { x: e.clientX, y: e.clientY, id: e.pointerId, mouse: e.pointerType !== "touch" };
      LIFT.to = calm ? 0 : 1; moveLens(b); run();                  // the lens heads for the day you press, and swells
    });
    grid.addEventListener("pointermove", function (e) {
      if (!start || e.pointerId !== start.id || !start.mouse) return;
      if (!dragging) {
        if (Math.abs(e.clientX - start.x) + Math.abs(e.clientY - start.y) < 6) return;
        dragging = true; cal.classList.add("dragging");
        try { grid.setPointerCapture(e.pointerId); } catch (err) {}
      }
      var r = grid.getBoundingClientRect(), days = enabledDays();
      if (!days.length) return;
      var first = boxOf(days[0]), lastB = boxOf(days[days.length - 1]);
      var minX = boxOf(grid.querySelector(".cal-day")).x, maxX = minX + 6 * (lastB.w || 40);
      X.to = Math.min(Math.max(e.clientX - r.left, minX), maxX);
      Y.to = Math.min(Math.max(e.clientY - r.top, first.y), lastB.y);
      var near = nearestDay(X.to, Y.to);
      if (near && near !== goalBtn) mark(near);
      run();
    });
    function release(e) {
      if (!start || (e && e.pointerId !== start.id)) return;
      var wasDrag = dragging; dragging = false; start = null; LIFT.to = 0; cal.classList.remove("dragging");
      try { grid.releasePointerCapture(e.pointerId); } catch (err) {}
      if (wasDrag) {
        swallowClick = true; setTimeout(function () { swallowClick = false; }, 0);
        var near = nearestDay(X.v, Y.v);
        if (near && e.type === "pointerup") { choose(parse(near.getAttribute("data-date"))); return; }
        var sel = grid.querySelector(".cal-day.chosen");
        if (sel) moveLens(sel); else lens.classList.add("hidden");
      }
      run(); pressed = null;
    }
    grid.addEventListener("pointerup", release);
    grid.addEventListener("pointercancel", release);
    grid.addEventListener("click", function (e) {
      if (swallowClick) { e.preventDefault(); return; }
      var b = e.target.closest("button.cal-day");
      if (!b || b.disabled) return;
      choose(parse(b.getAttribute("data-date")));
    });
    grid.addEventListener("keydown", keys);
    /* beforetoggle runs at once (toggle comes a moment later): a click on the field that closed the calendar
       must see that it just closed, or it would open it again */
    cal.addEventListener("beforetoggle", function (e) {
      if (e.newState === "closed") lastClose = { input: field, t: Date.now() };
    });
    cal.addEventListener("toggle", function (e) {
      if (e.newState === "closed") {
        if (field) { field.classList.remove("cal-open"); field.setAttribute("aria-expanded", "false"); }
        field = null;
      }
    });
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, { passive: true, capture: true });
  }

  function place() {
    if (!field || !cal.matches(":popover-open")) return;
    var r = window.rsRestRect ? window.rsRestRect(field) : field.getBoundingClientRect(), w = cal.offsetWidth, h = cal.offsetHeight, gap = 8;
    var left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
    var below = r.bottom + gap + h <= window.innerHeight - 8 || r.top - gap - h < 8;
    cal.style.left = left + "px";
    cal.style.top = (below ? r.bottom + gap : r.top - gap - h) + "px";
    cal.style.transformOrigin = (Math.min(Math.max(r.left + 30 - left, 20), w - 20)) + "px " + (below ? "0" : "100%");
  }

  function limits() {
    // the field's own min/max, or (data-min/data-max) the other end of a From-To pair: days before From are greyed out
    // in the To calendar and the other way round, without the browser's own form check getting in the way
    return { min: parse(field && (field.min || field.getAttribute("data-min"))), max: parse(field && (field.max || field.getAttribute("data-max"))) };
  }

  function render(dir) {
    var first = new Date(view.getFullYear(), view.getMonth(), 1), start = addDays(first, -first.getDay());
    var today = new Date(), chosen = parse(field.value), lim = limits(), html = "";
    title.textContent = first.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    for (var i = 0; i < 42; i++) {
      var d = addDays(start, i), out = d.getMonth() !== view.getMonth();
      var off = (lim.min && d < lim.min) || (lim.max && d > lim.max);
      var cls = "cal-day" + (out ? " out" : "") + (same(d, today) ? " today" : "") + (same(d, chosen) ? " chosen" : "");
      if (i % 7 === 0) html += '<div class="cal-row" role="row">';
      html += '<button type="button" role="gridcell" class="' + cls + '" data-date="' + iso(d) + '" tabindex="-1"' +
        (off ? " disabled" : "") + (same(d, chosen) ? ' aria-selected="true"' : "") +
        ' aria-label="' + d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" }) + '">' +
        d.getDate() + "</button>";
      if (i % 7 === 6) html += "</div>";
    }
    grid.innerHTML = html;
    if (dir && !calm) {                                      // the new month slides in from the side you went
      // the same springs as the rest of the page (defined once, in style.css)
      var css = getComputedStyle(document.documentElement);
      var bouncy = css.getPropertyValue("--spring-bouncy").trim() || "ease-out";
      grid.animate([{ transform: "translateX(" + (dir * 26) + "px)" }, { transform: "none" }], { duration: 520, easing: bouncy });
      grid.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 300, easing: css.getPropertyValue("--spring-smooth").trim() || "ease-out" });
      title.animate([{ transform: "translateX(" + (dir * 12) + "px)", opacity: 0 }, { transform: "none", opacity: 1 }],
                    { duration: 460, easing: css.getPropertyValue("--spring-snappy").trim() || "ease-out" });
    }
    var sel = grid.querySelector(".cal-day.chosen");
    if (sel) moveLens(sel, true); else { lens.classList.add("hidden"); goalBtn = null; }
  }

  /* ---- the glass lens: placed from the layout (offsetLeft/Top), so it lines up while things animate ---- */
  function boxOf(btn) {                                   // the day's centre and size, relative to the grid (the lens's origin)
    return { x: btn.offsetLeft + btn.offsetWidth / 2, y: btn.offsetTop + btn.offsetHeight / 2, w: btn.offsetWidth, h: btn.offsetHeight };
  }
  function enabledDays() { return Array.prototype.slice.call(grid.querySelectorAll(".cal-day:not(:disabled)")); }
  function nearestDay(x, y) {
    var best = null, bd = 1e9;
    enabledDays().forEach(function (b) { var c = boxOf(b), d = Math.abs(c.x - x) + Math.abs(c.y - y) * 1.1; if (d < bd) { bd = d; best = b; } });
    return best;
  }
  function mark(btn) {                                    // the day the lens is heading for reads bold, like the chosen one
    if (goalBtn && goalBtn !== btn) goalBtn.classList.remove("goal");
    goalBtn = btn;
    if (btn) btn.classList.add("goal");
  }
  function paint() {
    var vx = X.s, vy = Y.s, speed = Math.sqrt(vx * vx + vy * vy), st = Math.min(speed / 1700, .3), fx = 1, fy = 1;
    if (Math.abs(vx) > Math.abs(vy)) { fx = 1 + st; fy = 1 - st * .3; } else { fy = 1 + st; fx = 1 - st * .3; }
    var up = 1 + .12 * LIFT.v;
    lens.style.width = lensW + "px"; lens.style.height = lensH + "px";
    lens.style.transform = "translate(" + (X.v - lensW / 2) + "px," + (Y.v - lensH / 2) + "px) scale(" +
      Math.max(.3, fx * up) + "," + Math.max(.3, fy * up) + ")";
  }
  function tick(now) {
    var dt = Math.min(.05, (now - last) / 1000 || .016); last = now;
    var k = dragging ? 520 : 230, c = dragging ? 34 : 21;       // tighter while it follows the pointer
    for (var n = Math.max(1, Math.round(dt / .004)), h = dt / n; n--;) { X.step(k, c, h); Y.step(k, c, h); LIFT.step(420, 26, h); }
    paint();
    if (!dragging && X.still(.05) && Y.still(.05) && LIFT.still(.002)) {
      X.v = X.to; Y.v = Y.to; X.s = Y.s = 0; LIFT.v = LIFT.to; paint(); raf = 0; return;
    }
    raf = requestAnimationFrame(tick);
  }
  function run() {
    if (calm) { X.v = X.to; Y.v = Y.to; LIFT.v = 0; paint(); return; }
    if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
  }
  /* send the lens to a day; "instant" puts it there without the trip (opening, or a new month) */
  function moveLens(btn, instant) {
    var b = boxOf(btn);
    lensW = b.w; lensH = b.h; X.to = b.x; Y.to = b.y;
    mark(btn);
    if (instant || lens.classList.contains("hidden")) {       // nothing chosen yet: appear on the day, don't fly in from a corner
      X.v = b.x; Y.v = b.y; X.s = Y.s = 0;
      lens.classList.remove("hidden"); paint(); return;
    }
    run();
  }

  function focusOn(d, keepView) {
    if (!keepView && (d.getMonth() !== view.getMonth() || d.getFullYear() !== view.getFullYear())) {
      var dir = d > view ? 1 : -1;
      view = new Date(d.getFullYear(), d.getMonth(), 1);
      render(dir);
    }
    focusDay = d;
    var b = grid.querySelector('[data-date="' + iso(d) + '"]');
    Array.prototype.forEach.call(grid.querySelectorAll(".cal-day"), function (x) { x.tabIndex = -1; });
    // the focus ring shows only for the keyboard: opened with the mouse, the glass lens already marks the day
    if (b) { b.tabIndex = 0; b.focus({ preventScroll: true, focusVisible: byKeys }); }
  }

  function keys(e) {
    if (!focusDay) return;
    byKeys = true;
    var step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key];
    if (step) { e.preventDefault(); focusOn(addDays(focusDay, step)); return; }
    if (e.key === "PageUp" || e.key === "PageDown") { e.preventDefault(); focusOn(addMonths(focusDay, e.key === "PageUp" ? -1 : 1)); return; }
    if (e.key === "Home") { e.preventDefault(); focusOn(addDays(focusDay, -focusDay.getDay())); return; }
    if (e.key === "End") { e.preventDefault(); focusOn(addDays(focusDay, 6 - focusDay.getDay())); return; }
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      var b = grid.querySelector('[data-date="' + iso(focusDay) + '"]');
      if (b && !b.disabled) { viaKeys = true; choose(focusDay); }
    }
  }

  function shift(n) {
    view = new Date(view.getFullYear(), view.getMonth() + n, 1);
    focusDay = addMonths(focusDay || view, n);
    render(n);
  }

  function setValue(v) {
    if (!field) return;
    field.value = v;
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

  /* choose a day: the lens lands on it, then the calendar closes a moment later so you see it land */
  function choose(d) {
    if (!d || !field) return;
    var lim = limits();
    if ((lim.min && d < lim.min) || (lim.max && d > lim.max)) return;
    if (d.getMonth() !== view.getMonth() || d.getFullYear() !== view.getFullYear()) {
      view = new Date(d.getFullYear(), d.getMonth(), 1);
      render(d > view ? 1 : -1);
    }
    setValue(iso(d));
    Array.prototype.forEach.call(grid.querySelectorAll(".cal-day.chosen"), function (x) { x.classList.remove("chosen"); x.removeAttribute("aria-selected"); });
    var b = grid.querySelector('[data-date="' + iso(d) + '"]');
    if (b) { b.classList.add("chosen"); b.setAttribute("aria-selected", "true"); moveLens(b); }
    clearTimeout(closing);
    closing = setTimeout(close, calm ? 0 : 260);
  }

  function close() {
    clearTimeout(closing);
    var f = field, keys = viaKeys;
    viaKeys = false;
    if (cal && cal.matches(":popover-open")) cal.hidePopover();
    if (f && keys) f.focus({ preventScroll: true });          // keyboard users carry on from the field
    else if (document.activeElement && cal.contains(document.activeElement)) document.activeElement.blur();
  }

  function open(input, keys) {
    byKeys = !!keys;
    pairLimits(input);
    if (!cal) build();
    if (field === input && cal.matches(":popover-open")) return;
    clearTimeout(closing);
    field = input;
    var v = parse(input.value) || new Date();
    view = new Date(v.getFullYear(), v.getMonth(), 1);
    focusDay = v;
    cal.showPopover();
    if (input._calIco && !calm) { var ic = input._calIco; ic.classList.remove("ico-play"); void ic.offsetWidth; ic.classList.add("ico-play"); }
    input.classList.add("cal-open");
    input.setAttribute("aria-expanded", "true");
    render(0);
    place();
    focusOn(v, true);
  }

  function pairLimits(input) {
    var f = input.form, other;
    if (!f) return;
    if (input.name === "date_to" && (other = f.elements.date_from)) input.setAttribute("data-min", other.value || "");
    if (input.name === "date_from" && (other = f.elements.date_to)) input.setAttribute("data-max", other.value || "");
  }

  function setup(input) {
    if (input.classList.contains("has-cal") || input.readOnly || input.hasAttribute("data-native")) return;
    input.classList.add("has-cal");
    input.setAttribute("aria-haspopup", "dialog");
    input.setAttribute("aria-expanded", "false");
    var wrap = document.createElement("span");
    wrap.className = "cal-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    /* the calendar icon is part of the field (clicking anywhere on the pill opens the calendar), and plays a short move */
    var ico = document.createElement("span");
    ico.className = "cal-ico";
    ico.setAttribute("aria-hidden", "true");
    ico.innerHTML = ICON;
    wrap.appendChild(ico);
    input._calIco = ico;
    /* A mouse press must not put the cursor into the day, month or year part: Chrome then paints that part
       blue, and no style can change that. So the press opens the calendar without focusing those parts.
       (Tab into the field and you can still type a date by hand.) A right click does nothing here. */
    input.addEventListener("mousedown", function (e) { if (e.button === 0 || e.button === 2) e.preventDefault(); });
    input.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    input.addEventListener("click", function () {
      if (input.disabled) return;
      if (lastClose.input === input && Date.now() - lastClose.t < 300) return;      // that same press just closed it
      open(input);
    });
    input.addEventListener("keydown", function (e) {
      // Chrome opens its own calendar on Alt+Down, F4 or Space: open this one instead
      if ((e.altKey && e.key === "ArrowDown") || e.key === "F4" || (e.key === " " && !e.target.value)) { e.preventDefault(); open(input, true); }
      if (e.key === "ArrowDown" && cal && cal.matches(":popover-open") && field === input) {
        e.preventDefault(); byKeys = true; var b = grid.querySelector('.cal-day[tabindex="0"]'); if (b) b.focus();
      }
    });
    input.addEventListener("input", function () {          // typed by hand: keep the open calendar in step
      if (field !== input || !cal.matches(":popover-open")) return;
      var d = parse(input.value);
      if (d) { view = new Date(d.getFullYear(), d.getMonth(), 1); focusDay = d; render(0); }
    });
  }

  function init() { Array.prototype.forEach.call(document.querySelectorAll('input[type="date"]'), setup); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
