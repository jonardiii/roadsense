/* RoadSense confirm dialog: the question is asked inside the page (same look as the rest of the app),
   not with the browser's own pop-up. Put data-confirm="Question?" on a <form>. Optional:
   data-confirm-title, data-confirm-ok (button label), data-confirm-tone="danger".
   The card grows out of the button that was pressed. Cancel and it shrinks back into that button, the way a sheet
   goes back to where it came from on iOS; on a delete button the trash can's lid, open while the question is asked,
   then closes again. Delete does the same (the card goes back into the trash can and the lid closes on it), and then
   the row slides out. */
(function () {
  "use strict";
  var dlg = null, pending = null, source = null, closing = 0;
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }

  function build() {
    dlg = el("dialog", "rs-confirm");
    dlg.setAttribute("aria-labelledby", "rs-confirm-title");
    dlg.setAttribute("aria-describedby", "rs-confirm-text");
    var card = el("div", "rs-confirm-card");
    var title = el("h2", "rs-confirm-title"); title.id = "rs-confirm-title";
    var text = el("p", "rs-confirm-text"); text.id = "rs-confirm-text";
    var row = el("div", "rs-confirm-actions");
    var cancel = el("button", "btn btn-ghost", "Cancel"); cancel.type = "button";
    var ok = el("button", "btn", "Confirm"); ok.type = "button";
    row.appendChild(cancel); row.appendChild(ok);
    card.appendChild(title); card.appendChild(text); card.appendChild(row);
    dlg.appendChild(card);
    document.body.appendChild(dlg);
    dlg._t = title; dlg._m = text; dlg._ok = ok; dlg._cancel = cancel;
    cancel.addEventListener("click", function () { finish(false); });
    ok.addEventListener("click", function () { finish(true); });
    dlg.addEventListener("cancel", function (e) { e.preventDefault(); finish(false); });   // Esc
    dlg.addEventListener("mousedown", function (e) { if (e.target === dlg) finish(false); });  // outside the card
  }

  function aimAt(btn) {           // where the card grows from (or goes back to): the middle of the pressed button
    // (measured where the card and the button sit at rest: the card may still be growing, the button springing back
    // from its press)
    var card = dlg.firstChild, cr = dlg.getBoundingClientRect(),
        from = btn && btn.getBoundingClientRect && (window.rsRestRect ? window.rsRestRect(btn) : btn.getBoundingClientRect());
    if (from && from.width && cr.width) {
      var fx = from.left + from.width / 2, fy = from.top + from.height / 2;
      card.style.setProperty("--ox", (fx - cr.left).toFixed(0) + "px");
      card.style.setProperty("--oy", (fy - cr.top).toFixed(0) + "px");
      // going back, the card goes all the way into the button: its middle ends on the button's middle, and it ends
      // no bigger than the button (it used to shrink toward it and fade out a little short of it)
      card.style.setProperty("--bx", (fx - (cr.left + cr.width / 2)).toFixed(1) + "px");
      card.style.setProperty("--by", (fy - (cr.top + cr.height / 2)).toFixed(1) + "px");
      card.style.setProperty("--bs", Math.max(0.04, Math.min(from.width / cr.width, from.height / cr.height)).toFixed(3));
    } else ["--ox", "--oy", "--bx", "--by", "--bs"].forEach(function (k) { card.style.removeProperty(k); });
  }
  function lid(btn, open) {
    if (!btn) return;
    btn._asking = open;
    if (btn.querySelector(".trash")) btn.classList.toggle("lid-open", open);
  }
  function bob(btn) {              // the button takes the card back: a small squash and spring, as a glass control does
    if (!btn.animate) return;
    btn.animate([{ transform: "scale(1)" }, { transform: "scale(1.07, .93)" }, { transform: "scale(.97, 1.03)" }, { transform: "scale(1)" }],
                { duration: 420, easing: "cubic-bezier(.3, 1.4, .5, 1)" });
  }
  var then = null;                        // what to do once the card has gone (the form, after a yes)
  function shut() {
    clearTimeout(closing); closing = 0;
    dlg.classList.remove("open", "closing", "confirming");
    dlg._ok.classList.remove("rs-chosen");
    if (dlg.open) dlg.close();
    var f = then; then = null;
    if (f) f();
  }

  // The card is gone into the button by 330 ms. The lid starts to close at 170 ms (as the card arrives) and takes
  // .55 s on a bouncy spring: shut by about 330 ms, its little bounce over by about 540 ms.
  var LID_AT = 170, CARD_GONE = 330, LID_LANDED = 560;
  function finish(answer) {
    if (!pending) return;
    var done = pending, btn = source; pending = null; source = null;
    if (answer && !calm && btn && btn.isConnected) {
      // yes: the chosen button lights up and the card goes back into the button it came from (Deactivate, Reactivate,
      // Delete...), as it does for Cancel; the button gives a small bob as it takes it, and the form is sent.
      dlg._ok.classList.add("rs-chosen");
      aimAt(btn);
      dlg.classList.remove("open"); dlg.classList.add("closing");
      if (btn.querySelector(".trash")) {
        // a delete: the trash can's lid closes on the card as it arrives, the same move as Cancel, and only once the
        // lid has landed does the row slide out (or the page go back to its list)
        setTimeout(function () { lid(btn, false); }, LID_AT);
        then = function () { setTimeout(function () { done(true); }, LID_LANDED - CARD_GONE); };
      } else {
        then = function () { bob(btn); done(true); };
      }
      closing = setTimeout(shut, CARD_GONE);
      return;
    }
    if (answer && !calm) {
      dlg._ok.classList.add("rs-chosen");
      dlg.classList.remove("open"); dlg.classList.add("confirming");
      then = function () { done(true); };
      closing = setTimeout(shut, 250);
      return;
    }
    if (answer || calm || !btn || !btn.isConnected) {
      shut();
      lid(btn, false);                    // (yes or no, the lid does not stay open)
      done(answer);
      return;
    }
    // no: the card shrinks back into the button it came from; the lid closes as it arrives
    aimAt(btn);
    dlg.classList.remove("open"); dlg.classList.add("closing");
    setTimeout(function () { lid(btn, false); }, LID_AT);
    closing = setTimeout(function () { shut(); try { btn.focus({ preventScroll: true }); } catch (e) {} }, CARD_GONE);
    done(false);
  }

  function ask(opts) {
    return new Promise(function (resolve) {
      if (!dlg) build();
      if (closing) shut();                      // still going back from the last question: finish that first
      pending = resolve; source = opts.btn || null;
      lid(source, true);
      var danger = opts.tone === "danger";
      dlg._t.textContent = opts.title;
      dlg._m.textContent = opts.message;
      dlg._ok.textContent = opts.ok;
      dlg._ok.className = "btn " + (danger ? "btn-danger rs-confirm-danger" : "btn-primary rs-confirm-go");
      dlg.showModal();
      /* the card grows out of the button that was pressed (Apple's glass morphs from its source) */
      var card = dlg.firstChild;
      aimAt(source || opts.fromEl);
      dlg.classList.remove("open"); void card.offsetWidth;
      dlg.classList.add("open");
      (danger ? dlg._cancel : dlg._ok).focus();      // a destructive question starts on the safe answer
    });
  }

  /* A delete that was confirmed goes the Apple way before the form is sent: a row slides out of its list and the rows
     under it close the gap on a spring; a whole page (a record, a driver) draws back and fades. The page that comes
     back has the row gone, and the Undo bar. */
  function leave(form, btn, go) {
    if (!calm && form.hasAttribute("data-back-into")) { backInto(form, go); return; }
    if (calm || !btn || !btn.querySelector || !btn.querySelector(".trash")) { go(); return; }
    var typed = form.querySelector("[name=confirm]");
    if (typed && typed.value.trim() !== "DELETE") { go(); return; }     // the server will say why nothing happened
    var row = btn.closest("tr"), rows;
    if (row) rows = [row];
    else if (typed && (rows = Array.prototype.slice.call(document.querySelectorAll(".main tbody tr[data-row]"))).length) {}
    else { backThenDelete(form, go); return; }
    rows.forEach(function (r, i) { setTimeout(function () { r.classList.add("rs-leaving"); }, Math.min(i, 10) * 35); });
    var wait = 230 + Math.min(rows.length - 1, 10) * 35;
    setTimeout(function () {
      // close the gap: the rows under it glide up from where they were
      var body = rows[0].parentNode, rest = Array.prototype.filter.call(body.children, function (r) { return rows.indexOf(r) < 0; });
      var before = rest.map(function (r) { return r.getBoundingClientRect().top; });
      rows.forEach(function (r) { r.style.display = "none"; });
      rest.forEach(function (r, i) {
        var dy = before[i] - r.getBoundingClientRect().top;
        if (dy) r.animate([{ transform: "translateY(" + dy + "px)" }, { transform: "none" }], { duration: 420, easing: "cubic-bezier(.2, 1.15, .35, 1)" });
      });
      setTimeout(go, 440);                        // once they have landed: the page that comes back is the same picture
    }, wait);
    window.addEventListener("pageshow", function (ev) {           // came back to this page from the browser's cache
      if (ev.persisted) { rows.forEach(function (r) { r.style.display = ""; r.classList.remove("rs-leaving"); }); }
    }, { once: true });
  }

  /* A whole page being deleted (a record, a driver) goes the way Apple's Mail and Notes do it: the page goes back to
     the list it was opened from (closing into its row, as Back does), and there its row slides out and the rows under
     it close the gap; then the Undo bar comes. The delete itself is sent from the list, once the row has gone. */
  /* "Deactivate instead" (or Reactivate) on a driver's delete page: it is done, and the page closes back into that
     driver's Deactivate / Reactivate button on the list, the way Cancel closes it into the trash can; the Undo bar
     comes with the list. */
  function backInto(form, go) {
    var back = document.querySelector("a.btn-back[data-back]");
    if (!back || !window.fetch) { go(); return; }
    fetch(form.action, { method: "POST", body: new FormData(form), redirect: "manual", credentials: "same-origin" })
      .then(function (r) { return r.type === "opaqueredirect" || (r.status >= 300 && r.status < 400); })
      .catch(function () { return false; })
      .then(function (ok) {
        if (!ok) { go(); return; }                               // (it did not go through: the plain way, with its message)
        try { sessionStorage.setItem("roadsense-back-into", JSON.stringify({ into: new URL(form.action, location.href).pathname, t: Date.now() })); } catch (e) {}
        back.click();
      });
  }
  var PENDING = "roadsense-delete-after-back";
  function backThenDelete(form, go) {
    var back = document.querySelector("a.btn-back[data-back]");
    if (!back || !window.fetch) { go(); return; }
    var fields = {};
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name && el.name !== "csrf_token" && (el.type !== "submit")) fields[el.name] = el.value;
    });
    try {
      sessionStorage.setItem(PENDING, JSON.stringify({ action: form.action, fields: fields, page: location.pathname,
        to: back.getAttribute("href"), t: Date.now() }));
    } catch (e) { go(); return; }
    back.click();                                                  // the same zoom back as the Back button
  }
  // on the list: take the row out, then send the delete and show the list again (scrolled where it is) with Undo
  function finishPending() {
    var k = null;
    try { k = JSON.parse(sessionStorage.getItem(PENDING) || "null"); sessionStorage.removeItem(PENDING); } catch (e) {}
    if (!k || Date.now() - k.t > 15000 || typeof k.action !== "string") return;
    var token = document.querySelector("input[name=csrf_token]");
    if (!token) return;
    var row = null;
    Array.prototype.some.call(document.querySelectorAll(".main tbody tr"), function (tr) {
      if (tr.querySelector('a[href="' + k.page + '"], a[href^="' + k.page + '?"]')) { row = tr; return true; }
      return false;
    });
    function send() {
      var body = new FormData();
      body.append("csrf_token", token.value);
      Object.keys(k.fields || {}).forEach(function (n) { body.append(n, k.fields[n]); });
      fetch(k.action, { method: "POST", body: body, redirect: "manual", credentials: "same-origin" })
        .catch(function () {})
        .then(function () {
          try { sessionStorage.setItem("roadsense-keep-scroll", JSON.stringify({ at: location.pathname + location.search, y: window.scrollY, t: Date.now() })); } catch (e) {}
          location.replace(location.href);                       // the list again, without the row, with Undo
        });
    }
    if (!row || calm) { send(); return; }
    // once the zoom back has landed (it takes about .7 s from when this page started)
    var wait = Math.max(150, 820 - (window.performance ? performance.now() : 0));
    setTimeout(function () {
      row.classList.add("rs-leaving");
      setTimeout(function () {
        var body = row.parentNode, rest = Array.prototype.filter.call(body.children, function (r) { return r !== row; });
        var before = rest.map(function (r) { return r.getBoundingClientRect().top; });
        row.style.display = "none";
        rest.forEach(function (r, i) {
          var dy = before[i] - r.getBoundingClientRect().top;
          if (dy) r.animate([{ transform: "translateY(" + dy + "px)" }, { transform: "none" }], { duration: 420, easing: "cubic-bezier(.2, 1.15, .35, 1)" });
        });
        setTimeout(send, 380);
      }, 260);
    }, wait);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", finishPending); else finishPending();

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.getAttribute || !form.hasAttribute("data-confirm")) return;
    e.preventDefault();
    var message = form.getAttribute("data-confirm");
    if (typeof HTMLDialogElement === "undefined") {          // a very old browser: fall back to its own question
      if (window.confirm(message)) form.submit();
      return;
    }
    ask({
      title: form.getAttribute("data-confirm-title") || "Are you sure?",
      message: message,
      ok: form.getAttribute("data-confirm-ok") || "Confirm",
      tone: form.getAttribute("data-confirm-tone") || "",
      btn: e.submitter || form.querySelector("[type=submit]"),
      fromEl: form
    }).then(function (yes) { if (yes) leave(form, e.submitter || form.querySelector("[type=submit]"), function () { keepPlace(); form.submit(); }); });
  }, true);
  // The list comes back scrolled to where it was. (glass.js notes the place when the form is first sent, but that
  // note lasts 15 seconds, and the question may have been on the screen for longer.)
  function keepPlace() {
    try { sessionStorage.setItem("roadsense-keep-scroll", JSON.stringify({ at: location.pathname + location.search, y: window.scrollY, t: Date.now() })); } catch (e) {}
  }
})();
