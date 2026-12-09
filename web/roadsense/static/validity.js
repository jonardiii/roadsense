/* The warning a field gives when it can't be sent ("Fill out this field."), in Liquid Glass, as the rest of the app:
   in place of the browser's own grey box, a small glass bubble springs out of the field, with the orange "!" Apple
   uses, says in a few words what the field needs, and goes again when you type, leave the field, or after a few
   seconds. The "!" moves as Apple's animated symbols do: its tile pops in on a spring, the mark draws itself, the dot
   drops into place and the whole tile gives a small wiggle. Every form in the app gets it by itself (the browser checks the form as before: required, email, length);
   a page can also show one with window.rsWarn(field, "Enter your password.") and shake the field with it, as a
   password field on a Mac shakes at a wrong password. */
(function () {
  var bubble = null, owner = null, timer = 0, shown = 0;
  var calm = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

  /* what the field needs, in Apple's words (short, sentence case, ending with a full stop) */
  function words(el) {
    var v = el.validity || {};
    if (v.valueMissing) {
      if (el.type === "checkbox") return "Select this box to continue.";
      if (el.tagName === "SELECT") {                  // (its own empty choice says what to pick: "Choose a driver.")
        var first = el.options[0], said = first && !first.value ? first.text.trim() : "";
        return /^(choose|select|pick)\b/i.test(said) ? said.replace(/[.\s]*$/, ".") : "Choose an option.";
      }
      if (el.type === "radio") return "Choose an option.";
      if (el.type === "password") return "Enter your password.";
      if (el.type === "email") return "Enter your email address.";
      return "Fill out this field.";
    }
    if (v.typeMismatch) return el.type === "email" ? "Enter a valid email address." : el.type === "url" ? "Enter a web address." : "Enter a valid value.";
    if (v.tooShort) return "Use at least " + el.minLength + " characters.";
    if (v.tooLong) return "Use no more than " + el.maxLength + " characters.";
    if (v.patternMismatch) return el.title || "Use the format shown.";
    if (v.rangeUnderflow) return "Enter " + el.min + " or more.";
    if (v.rangeOverflow) return "Enter " + el.max + " or less.";
    if (v.stepMismatch) return "Enter a whole number.";
    if (v.badInput) return "Enter a number.";
    return el.validationMessage || "Check this field.";
  }

  function build() {
    if (bubble) return bubble;
    bubble = document.createElement("div");
    bubble.className = "rs-warn";
    bubble.setAttribute("role", "alert");
    // one shape, the bubble and its arrow together (drawn in place(), to its size): the glass, its outline and its
    // shadow all follow it, so the arrow is part of the bubble and not a piece laid over its edge
    bubble.innerHTML = '<svg class="rs-warn-shadow" aria-hidden="true"><path/></svg><span class="rs-warn-glass" aria-hidden="true"></span>' +
      '<svg class="rs-warn-rim" aria-hidden="true"><path/></svg><span class="rs-warn-body"><span class="rs-warn-ico" aria-hidden="true"><svg viewBox="0 0 20 20" width="14" height="14"><path class="rs-warn-bar" d="M10 4.6v6.6" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" pathLength="1"/><circle class="rs-warn-dot" cx="10" cy="15" r="1.45" fill="currentColor"/></svg></span><span class="rs-warn-text"></span></span>';
    document.body.appendChild(bubble);
    return bubble;
  }
  var ARROW = 9, RADIUS = 15, HALF = 12;               // the arrow's height and half its base; the bubble's corners
  /* The outline of the bubble with its arrow, as one path: a rounded box, and on its top (or its bottom, when it
     opens above the field) an arrow that grows out of the edge in a smooth curve to a softly rounded tip. */
  function outline(w, h, ax, up) {
    var A = ARROW, r = RADIUS, t = HALF;
    ax = Math.max(r + t, Math.min(w - r - t, ax));
    var y = function (v) { return up ? h - v : v; };     // (mirrored when the arrow is at the bottom)
    return "M" + r + "," + y(A) +
      " L" + (ax - t) + "," + y(A) +
      " C" + (ax - t + 5.5) + "," + y(A) + " " + (ax - 3.2) + "," + y(0.9) + " " + ax + "," + y(0.9) +
      " C" + (ax + 3.2) + "," + y(0.9) + " " + (ax + t - 5.5) + "," + y(A) + " " + (ax + t) + "," + y(A) +
      " L" + (w - r) + "," + y(A) + " Q" + w + "," + y(A) + " " + w + "," + y(A + r) +
      " L" + w + "," + y(h - r) + " Q" + w + "," + y(h) + " " + (w - r) + "," + y(h) +
      " L" + r + "," + y(h) + " Q0," + y(h) + " 0," + y(h - r) +
      " L0," + y(A + r) + " Q0," + y(A) + " " + r + "," + y(A) + " Z";
  }
  /* under the field, its arrow near the field's left (where you start typing), kept inside the window */
  function place() {
    if (!bubble || !owner) return;
    var r = owner.getBoundingClientRect();
    if (!r.width && !r.height) { hide(); return; }
    var w = bubble.offsetWidth, h = bubble.offsetHeight, aim = r.left + Math.min(26, r.width / 4);
    var x = Math.max(8, Math.min(aim - 26, document.documentElement.clientWidth - w - 8));
    var below = r.bottom + 4, up = below + h > innerHeight - 8 && r.top - h - 4 > 8;
    var y = up ? r.top - h - 4 : below;
    bubble.classList.toggle("rs-warn-up", up);
    bubble.style.left = x + "px"; bubble.style.top = y + "px";
    var ax = Math.max(RADIUS + HALF, Math.min(w - RADIUS - HALF, aim - x));
    bubble.style.setProperty("--arrow", ax + "px");
    var key = [w, h, Math.round(ax), up].join();
    if (bubble.rsKey !== key) {
      bubble.rsKey = key;
      var d = outline(w, h, ax, up);
      bubble.querySelector(".rs-warn-glass").style.clipPath = "path('" + d + "')";
      [".rs-warn-rim", ".rs-warn-shadow"].forEach(function (sel) {
        var svg = bubble.querySelector(sel);
        svg.setAttribute("width", w); svg.setAttribute("height", h); svg.setAttribute("viewBox", "0 0 " + w + " " + h);
        svg.firstChild.setAttribute("d", d);
      });
    }
  }
  function show(el, text, shake) {
    build();
    // the field the bubble points at shows no focus ring, however it was reached (pressing Enter counts as the
    // keyboard, and the browser then rings the field it is sent to): the bubble shows which field it is, and the
    // ring would sit round it as a second outline. Until the field is left.
    document.querySelectorAll(".rs-flagged").forEach(function (f) { if (f !== el) f.classList.remove("rs-flagged"); });
    el.classList.add("rs-flagged");
    clearTimeout(timer);
    var again = owner === el && bubble.classList.contains("on");
    owner = el;
    bubble.querySelector(".rs-warn-text").textContent = text;
    place();
    if (!again) { bubble.classList.remove("on"); void bubble.offsetWidth; }
    bubble.classList.add("on");
    // the "!" plays its little move every time a field warns, again too (style.css .rs-warn.play)
    bubble.classList.remove("play"); void bubble.offsetWidth; bubble.classList.add("play");
    shown = Date.now();
    if (shake && !calm && el.animate) {
      el.animate([{ transform: "translateX(0)" }, { transform: "translateX(-9px)" }, { transform: "translateX(8px)" },
                  { transform: "translateX(-6px)" }, { transform: "translateX(4px)" }, { transform: "translateX(0)" }],
                 { duration: 420, easing: "ease-out" });
    }
    timer = setTimeout(hide, 4200);
  }
  function hide() {
    clearTimeout(timer);
    if (bubble) bubble.classList.remove("on", "play");
    owner = null;
  }

  /* the browser's own checks, shown in glass: only the first field that needs something, which also gets the focus */
  document.addEventListener("invalid", function (e) {
    var el = e.target;
    e.preventDefault();                                 // (no grey box from the browser)
    var form = el.form;
    if (form && form.rsWarned && Date.now() - form.rsWarned < 60) return;   // (one bubble per press of the button)
    if (form) form.rsWarned = Date.now();
    // (taken to the field without the keyboard's focus ring: the bubble already points at it, as on a Mac)
    try { el.focus({ preventScroll: false, focusVisible: false }); } catch (err) { el.focus(); }
    show(el, words(el));
  }, true);
  ["input", "change"].forEach(function (n) {
    document.addEventListener(n, function (e) { if (owner && e.target === owner) hide(); }, true);
  });
  document.addEventListener("focusout", function (e) {
    if (e.target.classList && e.target.classList.contains("rs-flagged") && Date.now() - shown > 150) e.target.classList.remove("rs-flagged");
    if (owner && e.target === owner && Date.now() - shown > 150) hide();
  }, true);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && owner) hide(); });
  window.addEventListener("scroll", place, { passive: true, capture: true });
  window.addEventListener("resize", place);

  window.rsWarn = function (el, text, shake) { if (el) { try { el.focus({ focusVisible: false }); } catch (err) {} show(el, text, shake); } };
  window.rsWarnHide = hide;
})();
