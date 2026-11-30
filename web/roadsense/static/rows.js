/* Lists (violations, vehicles, drivers, repeat plates...): one row is always selected, as in an Apple list, and a
   liquid-glass pill marks it, as the sidebar marks its page. A list opens with its first row selected (the newest
   violation), or with the row you last chose in it, which it remembers in this tab (so after you open a record and come
   back, the glass is on that record). Pointing at rows does nothing; click another row and the glass glides there on
   a spring (with speed and weight, stretching a little as it moves fast). It does not fade away when you click
   elsewhere; if its row is deleted it moves to the next one. Keyboard focus in a row selects it too. It sits behind
   the row's words and buttons, a little inside the row, so nothing is covered and nothing is cut off.
   As with the sidebar's lens, you can hold the mouse button down on a row and drag the glass up and down the list: it
   swells a little and follows the pointer; let go and it drops onto the nearest row, which is then selected. */
(function () {
  "use strict";
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  var fine = !window.matchMedia || matchMedia("(hover: hover) and (pointer: fine)").matches;

  function Spring(v) { this.v = v; this.to = v; this.s = 0; }
  Spring.prototype.step = function (k, c, dt) { this.s += (-k * (this.v - this.to) - c * this.s) * dt; this.v += this.s * dt; };
  Spring.prototype.still = function (e) { return Math.abs(this.v - this.to) < e && Math.abs(this.s) < e * 20; };

  function setup(wrap, n) {
    var table = wrap.querySelector("table"), body = table && table.tBodies[0];
    if (!body || !body.rows.length) return;
    // only lists you work in (rows with a record, a link or a button); a plain table of numbers or a log has none
    if (!body.querySelector("tr[data-row], a[href], button")) return;
    var KEY = "roadsense-row:" + location.pathname + ":" + n;
    function keyOf(tr) {
      var a = tr.querySelector("a[href]");
      return tr.getAttribute("data-row") || (a && a.getAttribute("href")) || "i" + Array.prototype.indexOf.call(body.rows, tr);
    }
    function save(tr) { try { sessionStorage.setItem(KEY, keyOf(tr)); } catch (e) {} }
    var lens = document.createElement("span");
    lens.className = "row-lens";
    lens.setAttribute("aria-hidden", "true");
    wrap.insertBefore(lens, wrap.firstChild);
    wrap.classList.add("has-row-lens");
    var Y = new Spring(0), H = new Spring(0), O = new Spring(0), P = new Spring(0), L = new Spring(0);
    // the jelly: held, it leans toward the pointer sideways and stretches that way (a few pixels, never past the
    // list's edge), and wobbles back when let go
    var JX = new Spring(0), JS = new Spring(0);
    var row = null, raf = 0, last = 0, shown = false, INSET = 3, drag = null, dragging = false, swallow = false;

    // Measured in the list's own size, not as it looks on screen: while the app is still opening (just logged in, or
    // a page growing out of a click) everything is drawn scaled down, and a pill measured then stayed that small.
    function box(tr) {
      var w = wrap.getBoundingClientRect(), r = tr.getBoundingClientRect(), t = table.getBoundingClientRect();
      var k = wrap.offsetWidth ? w.width / wrap.offsetWidth : 1;
      if (!(k > 0.01)) k = 1;
      lens.style.left = ((t.left - w.left) / k + wrap.scrollLeft).toFixed(1) + "px";
      lens.style.width = (t.width / k).toFixed(1) + "px";
      return { y: (r.top - w.top) / k + wrap.scrollTop + INSET, h: r.height / k - 2 * INSET };
    }
    function paint() {
      // it never grows wider than the list (so it cannot reach past the panel's edge): a press narrows it a touch, and
      // held for dragging or moving fast it swells and stretches up and down only
      var st = Math.min(Math.abs(Y.s) / 2600, .18), press = 1 - .012 * P.v;
      var sx = press * (1 - st * .04) * (1 - .012 * L.v), sy = press * (1 + st) * (1 + .1 * L.v);
      lens.style.height = Math.max(0, H.v).toFixed(2) + "px";
      sx *= 1 + JS.v; sy *= 1 - JS.v * 2;
      lens.style.transform = "translate(" + JX.v.toFixed(2) + "px," + Y.v.toFixed(2) + "px) scale(" + sx.toFixed(4) + "," + sy.toFixed(4) + ")";
      lens.style.opacity = Math.max(0, Math.min(1, O.v)).toFixed(3);
    }
    function tick(now) {
      var dt = Math.min(.05, (now - last) / 1000 || .016); last = now;
      for (var n = Math.max(1, Math.round(dt / .004)), h = dt / n; n--;) {
        var k = dragging ? 620 : 300, c = dragging ? 40 : 26;        // tighter while it follows the pointer
        Y.step(k, c, h); H.step(k, c, h); O.step(260, 30, h); P.step(500, 28, h); L.step(420, 26, h);
        var jk = drag ? 520 : 300, jc = drag ? 30 : 13;              // gentle while held, bouncy when let go
        JX.step(jk, jc, h); JS.step(jk, jc, h);
      }
      paint();
      if (!dragging && !drag && Y.still(.05) && H.still(.05) && O.still(.002) && P.still(.002) && L.still(.002) && JX.still(.05) && JS.still(.0005)) {
        Y.v = Y.to; H.v = H.to; O.v = O.to; P.v = P.to; L.v = L.to; JX.v = JS.v = 0; paint(); raf = 0; return;
      }
      raf = requestAnimationFrame(tick);
    }
    function run() {
      if (calm) { Y.v = Y.to; H.v = H.to; O.v = O.to; P.v = 0; L.v = 0; paint(); return; }
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
    }
    function mark(tr) {
      if (row === tr) return;
      if (row) row.classList.remove("lens-on");
      row = tr;
      if (row) row.classList.add("lens-on");
    }
    function go(tr, quiet) {
      if (!tr || tr.parentNode !== body || tr.classList.contains("rs-leaving")) return;
      var b = box(tr);
      if (!shown) { Y.v = b.y; H.v = b.h; Y.s = H.s = 0; }        // appears in place, then follows
      Y.to = b.y; H.to = b.h; O.to = 1; shown = true;
      mark(tr); run();
      if (!quiet) save(tr);
    }
    function away() { O.to = 0; P.to = 0; shown = false; mark(null); run(); }
    // its row is going (deleted): the glass moves to the row after it (or before it, at the end of the list)
    function moveOn(gone) {
      var list = Array.prototype.filter.call(body.rows, function (r) { return r !== gone && r.offsetHeight && !r.classList.contains("rs-leaving"); });
      if (!list.length) { away(); return; }
      var i = Array.prototype.indexOf.call(body.rows, gone), next = null;
      for (var j = i + 1; j < body.rows.length && !next; j++) if (list.indexOf(body.rows[j]) >= 0) next = body.rows[j];
      for (j = i - 1; j >= 0 && !next; j--) if (list.indexOf(body.rows[j]) >= 0) next = body.rows[j];
      next = next || list[0];
      save(next);                                                  // (the page that comes back after the delete opens on it)
      setTimeout(function () { go(next); }, 480);                  // once the rows under it have closed up
    }

    // press a row: it is selected (the glass comes, or glides over from the row selected before) and gives a little
    body.addEventListener("pointerdown", function (e) {
      if (e.button) return;
      var tr = e.target.closest ? e.target.closest("tr") : null;
      if (!tr) return;
      if (e.pointerType === "touch") return;                       // a finger: chosen on the tap (below), not the touch
      go(tr); P.to = 1; run();
      if (!calm) drag = { id: e.pointerId, y: e.clientY, x: e.clientX };
    });
    // on a phone a row is chosen when it is tapped, so a swipe that scrolls the list does not light rows up on the way
    body.addEventListener("click", function (e) {
      if (swallow) return;
      var tr = e.target.closest ? e.target.closest("tr") : null;
      if (tr && tr !== row && (!e.pointerType || e.pointerType === "touch")) go(tr);
    });
    // hold and drag: the glass follows the pointer along the rows, then drops onto the nearest one
    function rowsNow() { return Array.prototype.filter.call(body.rows, function (r) { return r.offsetHeight && !r.classList.contains("rs-leaving"); }); }
    function nearest(y) {
      var best = null, bd = 1e9;
      rowsNow().forEach(function (r) { var b = box(r), d = Math.abs(b.y + b.h / 2 - y); if (d < bd) { bd = d; best = r; } });
      return best;
    }
    body.addEventListener("pointermove", function (e) {
      if (!drag || e.pointerId !== drag.id) return;
      var dx = e.clientX - drag.x, wide = lens.offsetWidth || 600;
      JX.to = Math.max(-6, Math.min(6, dx * .16)); JS.to = Math.min(Math.abs(dx) / 300, 3 / wide); run();   // inside the list's room
      if (!dragging) {
        if (Math.abs(e.clientY - drag.y) < 6) return;
        dragging = true; L.to = 1; P.to = 0;
        wrap.classList.add("lens-dragging");
        try { body.setPointerCapture(e.pointerId); } catch (err) {}
        if (window.getSelection) window.getSelection().removeAllRanges();
      }
      e.preventDefault();
      var list = rowsNow();
      if (!list.length) return;
      var w = wrap.getBoundingClientRect(), y = e.clientY - w.top + wrap.scrollTop;
      var first = box(list[0]), lastB = box(list[list.length - 1]), near = nearest(y);
      var nb = box(near);
      H.to = nb.h;
      Y.to = Math.min(Math.max(y - nb.h / 2, first.y), lastB.y);
      mark(near); run();
    });
    function drop(e) {
      if (!drag || (e && e.pointerId !== drag.id)) return;
      var was = dragging; drag = null; dragging = false; L.to = 0; P.to = 0; JX.to = 0; JS.to = 0;
      wrap.classList.remove("lens-dragging");
      if (was) {
        swallow = true; setTimeout(function () { swallow = false; }, 0);    // the click that ends a drag opens nothing
        var near = nearest(Y.v + H.v / 2);
        if (near) { var b = box(near); Y.to = b.y; H.to = b.h; mark(near); }
      }
      run();
    }
    body.addEventListener("dragstart", function (e) { if (drag) e.preventDefault(); });   // not the browser's link dragging
    body.addEventListener("pointerup", drop);
    body.addEventListener("pointercancel", drop);
    body.addEventListener("lostpointercapture", function (e) { if (dragging) drop({ pointerId: e.pointerId }); });
    body.addEventListener("click", function (e) { if (swallow) { e.preventDefault(); e.stopPropagation(); swallow = false; } }, true);
    document.addEventListener("pointerup", function (e) { if (P.to && !dragging) { P.to = 0; run(); } if (drag && !dragging && e.pointerId === drag.id) { drag = null; JX.to = 0; JS.to = 0; run(); } });

    // the light on the glass follows the pointer while it is over the selected row
    if (fine) body.addEventListener("pointermove", function (e) {
      if (!row || !row.contains(e.target)) return;
      var r = lens.getBoundingClientRect();
      lens.style.setProperty("--mx", (e.clientX - r.left).toFixed(0) + "px");
      lens.style.setProperty("--my", (e.clientY - r.top).toFixed(0) + "px");
    });
    body.addEventListener("focusin", function (e) { var tr = e.target.closest("tr"); if (tr && e.target.matches(":focus-visible")) go(tr); });
    // a row going away (deleted) hands the glass to the next row
    new MutationObserver(function () {
      if (row && (row.classList.contains("rs-leaving") || !row.isConnected)) { var gone = row; mark(null); moveOn(gone); }
    }).observe(body, { attributes: true, subtree: true, attributeFilter: ["class", "style"], childList: true });
    // the list opens with its row already selected, the glass in place from the first frame: the row last chosen
    // here, or the first (the newest)
    // just brought back by Undo: it is selected again (read from the page itself, so it does not wait for undo.js)
    var start = body.querySelector("tr.rs-restored"), sh = document.querySelector(".shell[data-restored]");
    if (!start && sh) sh.getAttribute("data-restored").split(" ").some(function (key) {
      start = key ? Array.prototype.filter.call(body.rows, function (r) { return r.getAttribute("data-row") === key; })[0] || null : null;
      return !!start;
    });
    if (start) save(start);
    else try { var k = sessionStorage.getItem(KEY); if (k) start = Array.prototype.filter.call(body.rows, function (r) { return keyOf(r) === k; })[0]; } catch (e) {}
    go(start || body.rows[0], true);
    O.v = 1; paint();
    var refit = function () { if (row && shown && !dragging) { var b = box(row); Y.v = Y.to = b.y; H.v = H.to = b.h; paint(); } };
    if (window.ResizeObserver) new ResizeObserver(refit).observe(table);
    // and fitted again once the page has finished opening (fonts, the opening animation), whatever happened before
    window.addEventListener("load", refit);
    document.addEventListener("animationend", function (e) { if (e.target === document.querySelector(".shell") || e.target === document.querySelector(".main")) refit(); });
  }

  function init() { Array.prototype.forEach.call(document.querySelectorAll(".main .table-wrap"), function (w, i) { setup(w, i); }); }
  // base.html runs this at the end of the page, before the browser draws it, so the glass is on its row in the very
  // first frame (a reload, or a page opened from the logo, used to show the list for a moment without it: a blink)
  if (document.readyState !== "loading" || document.querySelector(".main")) init();
  else document.addEventListener("DOMContentLoaded", init);
})();
